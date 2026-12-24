"""Normalize Windows XML to a narrow metadata allowlist and classify by exact source."""

import re
from datetime import datetime, timezone
from xml.etree import ElementTree as ET
from core.windows_event_reader import CHANNELS

LEVELS = {0:"LogAlways", 1:"Critical", 2:"Error", 3:"Warning", 4:"Information", 5:"Verbose"}
RULES = {}


def rule(channel, providers, ids, category, title, action):
    for provider in providers:
        for event_id in ids:
            RULES[channel,provider.casefold(),event_id] = (category,title,action)


rule("System", ["Microsoft-Windows-Kernel-Power"], [41], "restart",
     "Windows restarted without a clean shutdown",
     "Check earlier events and any bugcheck record. This alone does not identify a PSU fault.")
rule("System", ["EventLog"], [6008], "restart",
     "Windows reported an unexpected previous shutdown",
     "Compare with restart and bugcheck records. The log time may be later than the outage.")
rule("System", ["EventLog"], [6005,6006], "context",
     "Event Log service started or stopped",
     "Use this service event as timeline context, not as proof of a crash.")
rule("System", ["User32"], [1074], "context",
     "A shutdown or restart was requested",
     "Check whether a user, update or application requested this restart.")
rule("System", ["Microsoft-Windows-WER-SystemErrorReporting","BugCheck"], [1001],
     "bugcheck", "Windows reported a system bugcheck",
     "Compare the stop code with the dump and nearby system events before naming a cause.")
rule("Application", ["Application Error"], [1000], "application",
     "An application fault was recorded",
     "Identify the application and faulting module locally in Event Viewer; check recurrence.")
rule("Application", ["Application Hang"], [1002], "application",
     "An application stopped responding",
     "Compare with resource usage and other events near this time.")
rule("Application", ["Windows Error Reporting"], [1001], "report",
     "Windows Error Reporting created a report",
     "Check the report type locally. A report alone does not establish a system crash.")
rule("System", ["disk"], [157], "disk_removal",
     "Windows reported a disk surprise removal",
     "Review connection and power history. Check the disk identity before attributing this to USB.")
rule("System", ["disk"], [153], "storage",
     "Windows retried a disk I/O request",
     "Check recurrence, storage counters and connections; one retry is not proof of drive failure.")
rule("System", ["disk"], [7], "storage",
     "A disk bad-block event was reported",
     "Prioritize a backup and review the affected device's diagnostics.")
rule("System", ["storahci","stornvme","iaStorA","iaStorAC","iaStorVD","storport"], [129],
     "storage", "A storage reset was reported",
     "Inspect repeated timeouts, controller drivers, connections and storage health.")
rule("System", ["Ntfs","Microsoft-Windows-Ntfs"], [55,98], "filesystem",
     "Windows reported a filesystem issue or check request",
     "Read the original NTFS event locally and back up important data before considering repairs.")
rule("System", ["Microsoft-Windows-WHEA-Logger"], [1,17,18,19,20,46,47], "hardware",
     "Windows hardware error reporting recorded an event",
     "Review the component and corrected/uncorrected status locally; do not infer a failed part.")
rule("System", ["Display"], [4101], "display",
     "A display driver recovery was reported",
     "Review recurrence and compare the timing with GPU load and driver changes.")
rule("System", ["Microsoft-Windows-Kernel-PnP"], [219], "driver",
     "Plug and Play reported a driver load issue",
     "Check the device and driver in Event Viewer; this may not concern a USB disk.")
rule("Microsoft-Windows-CodeIntegrity/Operational", ["Microsoft-Windows-CodeIntegrity"], [3033],
     "code_integrity", "Code Integrity recorded a signing-level issue",
     "Check the named component locally. Do not disable protections or infer a crash from this alone.")


def classify(channel, provider, event_id):
    category, title, action = RULES.get((channel,provider.casefold(),event_id), (
        "other", "No specific interpretation for this provider and event ID",
        "Open this channel and record ID in Event Viewer to review the original event."))
    return dict(category=category, title=title, next_step=action)


def _number(s, low, high):
    if not isinstance(s,str) or not re.fullmatch(r"[0-9]{1,19}",s):
        raise ValueError("Missing or malformed event number.")
    value = int(s)
    if not low <= value <= high:
        raise ValueError("Event number out of range.")
    return value

def _named_event_data(root):
    """Read named EventData fields without retaining raw XML or free text."""
    result = {}
    for item in root.findall("./{*}EventData/{*}Data"):
        name = item.get("Name", "")
        if name and len(name) <= 128:
            result[name] = (item.text or "").strip()
    return result


def _safe_token(value, pattern, max_length=128):
    """Return a bounded metadata token or None."""
    if not isinstance(value, str) or len(value) > max_length:
        return None
    if not re.fullmatch(pattern, value, re.IGNORECASE):
        return None
    return value


def _application_error_evidence(root):
    """Extract only explicitly allowlisted Application Error metadata."""
    data = _named_event_data(root)
    evidence = {}

    # Names must be simple filenames, never paths or arbitrary text.
    filename_pattern = r"[A-Za-z0-9_.() -]{1,128}"

    app = _safe_token(data.get("AppName", ""), filename_pattern)
    if app and "/" not in app and "\\" not in app:
        evidence["application_name"] = app

    app_version = _safe_token(data.get("AppVersion", ""), r"[A-Za-z0-9_.+-]{1,64}")
    if app_version:
        evidence["application_version"] = app_version

    module = _safe_token(data.get("ModuleName", ""), filename_pattern)
    if module and "/" not in module and "\\" not in module:
        evidence["faulting_module"] = module

    module_version = _safe_token(data.get("ModuleVersion", ""), r"[A-Za-z0-9_.+-]{1,64}")
    if module_version:
        evidence["module_version"] = module_version

    exception = _safe_token(data.get("ExceptionCode", ""), r"(?:0x)?[0-9a-f]{1,8}", 10)
    if exception:
        evidence["exception_code"] = "0x" + exception.removeprefix("0x").upper().zfill(8)

    offset = _safe_token(data.get("FaultingOffset", ""), r"(?:0x)?[0-9a-f]{1,16}", 18)
    if offset:
        evidence["fault_offset"] = "0x" + offset.removeprefix("0x").lower().zfill(16)

    pid = _safe_token(data.get("ProcessId", ""), r"(?:0x)?[0-9a-f]{1,8}", 10)
    if pid:
        evidence["process_id"] = "0x" + pid.removeprefix("0x").upper()

    creation = _safe_token(
        data.get("ProcessCreationTime", ""),
        r"(?:0x)?[0-9a-f]{1,16}", 18
    )
    if creation:
        evidence["process_creation_time"] = (
            "0x" + creation.removeprefix("0x").upper().zfill(16)
        )

    return evidence

def normalize(xml, expected):
    # Process only local event XML, never persist Computer, UserID, message,
    # paths, command lines, free-form data or raw XML.
    if not isinstance(xml,str) or len(xml)>2_097_152 or "<!DOCTYPE" in xml or "<!ENTITY" in xml:
        raise ValueError("Invalid event XML.")
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        raise ValueError("Malformed event XML.") from None
    if root.tag.split("}")[-1]!="Event":
        raise ValueError("Expected an event.")
    sys = root.find("{*}System")
    if sys is None:
        raise ValueError("Missing System metadata.")
    def field(name):
        return (sys.findtext("{*}"+name) or "").strip()
    channel = field("Channel")
    if channel != expected or expected not in CHANNELS:
        raise ValueError("Unexpected event channel.")
    p, t = sys.find("{*}Provider"), sys.find("{*}TimeCreated")
    provider = (p.get("Name","") if p is not None else "").strip()
    if not provider or len(provider)>256 or any(not c.isprintable() for c in provider):
        raise ValueError("Missing or invalid event provider.")
    raw = t.get("SystemTime","") if t is not None else ""
    # Windows sometimes reports seven fractional digits. Preserve the exact
    # source timestamp for cursor identity and truncate to microseconds for display.
    if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?(?:Z|[+-]\d\d:\d\d)",raw):
        raise ValueError("Missing or invalid event timestamp.")
    clean = re.sub(r"\.(\d+)", lambda m: "."+m[1][:6].ljust(6,"0"), raw)
    moment = datetime.fromisoformat(clean.replace("Z","+00:00")).astimezone(timezone.utc)
    event_id = _number(field("EventID"),0,65535)
    level = _number(field("Level") or "0",0,255)
    record = _number(field("EventRecordID"),1,2**63-1)

    info = {}

    if (channel == "System"
            and provider.casefold() == "microsoft-windows-kernel-power"
            and event_id == 41):
        data = _named_event_data(root)
        value = data.get("BugcheckCode", "")
        if re.fullmatch(r"[0-9]{1,10}", value):
            number = int(value)
            if 0 < number <= 0xffffffff:
                info["reported_bugcheck_code"] = f"0x{number:08X}"

    elif (channel == "Application"
            and provider.casefold() == "application error"
            and event_id == 1000):
        info = _application_error_evidence(root)


    return dict(channel=channel,provider=provider,event_id=event_id,record_id=record,
                level=level,source_time=raw,occurred_at=moment.timestamp(),evidence=info)
    

def describe(row):
    item=dict(row)
    item.update(classify(item["channel"],item["provider"],item["event_id"]))
    item["level_name"]=LEVELS.get(item["level"],"Other")
    item["timestamp_utc"]=datetime.fromtimestamp(item["occurred_at"],timezone.utc).isoformat(timespec="microseconds")
    return item


def recurring(records):
    """Group exact sources only within the currently returned rows."""
    groups = {}
    for row in records:
        key = tuple(row[k] for k in ("channel", "provider", "event_id"))
        group = groups.setdefault(key, {
            "channel": key[0], "provider": key[1], "event_id": key[2],
            "count": 0, "category": row["category"],
            "first_utc": row["timestamp_utc"], "last_utc": row["timestamp_utc"]
        })
        group["count"] += 1
        group["first_utc"] = min(group["first_utc"], row["timestamp_utc"])
        group["last_utc"] = max(group["last_utc"], row["timestamp_utc"])
    return sorted((g for g in groups.values() if g["count"] > 1),
                  key=lambda g: g["count"], reverse=True)
