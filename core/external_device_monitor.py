"""Phase 11: passive USB storage diagnostics. No repairs, benchmarks or writes.

Windows inventory uses the built-in Storage PowerShell module. Raw psutil
counters are matched only to an exact PhysicalDrive<number> key. The scan
works in a bounded background worker; consumers keep their thread ownership.
"""
import base64
import hashlib
import json
import math
import os
import re
import subprocess
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

MIB = 1024 ** 2
COUNTERS = ("read_bytes", "write_bytes", "read_count", "write_count",
            "read_time", "write_time")
RELIABILITY_FIELDS = ("temperature", "wear", "power_on_hours",
                      "read_errors_total", "write_errors_total",
                      "read_errors_uncorrected", "write_errors_uncorrected")
# A fixed command, not interpolated from device names or user input.
SCRIPT = r'''
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$rows = @()
$disks = @(Get-Disk -ErrorAction Stop)
foreach ($d in $disks) {
    if ([string]$d.BusType -notin @('USB','7')) { continue }
    $volumes = @()
    $volume_error = $null
    try {
        foreach ($p in @(Get-Partition -Disk $d -ErrorAction Stop)) {
            # No letter requirement; use the associated partition, not a guessed join.
            try {
                foreach ($v in @(Get-Volume -Partition $p -ErrorAction Stop)) {
                    $volumes += [ordered]@{
                        letter = if ($v.DriveLetter -and [int][char]$v.DriveLetter -ne 0) { [string]$v.DriveLetter } else { $null }
                        filesystem = [string]$v.FileSystem
                        health = [string]$v.HealthStatus
                        size = $v.Size
                        free = $v.SizeRemaining
                        partition_number = $p.PartitionNumber
                    }
                }
            } catch { $volume_error = 'One or more partition volumes unavailable.' }
        }
    } catch { $volume_error = 'Partition inventory unavailable.' }
    $reliability = $null
    $reliability_error = $null
    if ($collectReliability) {
        try {
            $r = @(Get-StorageReliabilityCounter -Disk $d -ErrorAction Stop)
            if ($r.Count -eq 1) {
                $r = $r[0]
                $reliability = [ordered]@{
                    temperature = $r.Temperature
                    wear = $r.Wear
                    power_on_hours = $r.PowerOnHours
                    read_errors_total = $r.ReadErrorsTotal
                    write_errors_total = $r.WriteErrorsTotal
                    read_errors_uncorrected = $r.ReadErrorsUncorrected
                    write_errors_uncorrected = $r.WriteErrorsUncorrected
                }
            } else { $reliability_error = 'No unique reliability record.' }
        } catch { $reliability_error = 'Reliability counters unavailable or access denied.' }
    }
    $rows += [ordered]@{
        number = $d.Number
        name = [string]$d.FriendlyName
        unique_id = [string]$d.UniqueId
        serial = [string]$d.SerialNumber
        bus = [string]$d.BusType
        size = $d.Size
        health = [string]$d.HealthStatus
        operational = @($d.OperationalStatus | ForEach-Object { [string]$_ })
        partition_style = [string]$d.PartitionStyle
        is_read_only = $d.IsReadOnly
        is_offline = $d.IsOffline
        volumes = @($volumes)
        volume_error = $volume_error
        reliability = $reliability
        reliability_error = $reliability_error
        reliability_attempted = [bool]$collectReliability
    }
}
[ordered]@{disks=@($rows)} | ConvertTo-Json -Depth 7 -Compress
'''


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def number(value):
    if type(value) in (int, float) and math.isfinite(value) and value >= 0:
        return value
    return None


def positive_id(value):
    # Avoid empty/common all-zero placeholders. Identity remains best effort:
    # even nonempty vendor IDs may be shared or change across ports/bridges.
    v = str(value or "").strip().casefold()
    compact = re.sub(r"[^a-z0-9]", "", v)
    if not compact or set(compact) == {"0"} or compact in {"unknown", "none", "na", "notavailable"}:
        return None
    return v


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:32]


def disk_number(value):
    if type(value) is int and 0 <= value < 2**32:
        return value
    return None


def health_label(value):
    text = str(value or "").strip().casefold()
    # Storage module normally exposes friendly enum strings. Unknown numeric
    # or vendor values are left unknown rather than guessing.
    return text if text in ("healthy", "warning", "unhealthy") else "unknown"


def normalize_volume(row):
    size, free = number(row.get("size")), number(row.get("free"))
    used = round((size-free)/size*100, 2) if size and free is not None and free <= size else None
    return {"letter": row.get("letter") or None,
            "partition_number": disk_number(row.get("partition_number")),
            "filesystem": row.get("filesystem") or None,
            "reported_health": health_label(row.get("health")),
            "size_bytes": size, "free_bytes": free if used is not None else None,
            "used_percent": used}


def findings_for(device, changes):
    result = []
    def add(code, severity, message, recommendation):
        result.append(dict(code=code, severity=severity, message=message,
                           recommendation=recommendation))
    states = [device["reported_health"]] + [v["reported_health"] for v in device["volumes"]]
    if "unhealthy" in states:
        add("reported_unhealthy", "WARNING", "Windows reports an unhealthy disk or volume.",
            "Back up important data; inspect storage events and run authorized vendor diagnostics.")
    elif "warning" in states:
        add("reported_warning", "WARNING", "Windows reports a storage health warning.",
            "Back up important data and investigate the reported warning.")
    if device["is_offline"] is True:
        add("offline", "INFO", "Windows reports this disk offline.",
            "Check whether the offline state is intentional; no automatic changes were made.")
    if device["is_read_only"] is True:
        add("read_only", "INFO", "Windows reports this disk read-only.",
            "Check whether write protection is intentional.")
    for v in device["volumes"]:
        if v["used_percent"] is not None and v["used_percent"] >= 95:
            add("volume_almost_full", "INFO", "A volume is at least 95% occupied.",
                "Review free space; back up before removing files.")
            break
    r = device["reliability"]
    if any((r.get(k) or 0)>0 for k in ("read_errors_uncorrected", "write_errors_uncorrected")):
        add("historical_uncorrected_errors", "WARNING", "Device reports historical uncorrected I/O errors.",
            "Back up data and compare subsequent counters; inspect USB connection and device logs.")
    if any(changes.get(k, 0)>0 for k in ("read_errors_uncorrected", "write_errors_uncorrected")):
        add("uncorrected_errors_increased", "WARNING", "An uncorrected I/O counter increased.",
            "Back up important files and investigate before further heavy transfers.")
    if not any(v is not None for v in r.values()):
        add("reliability_unavailable", "INFO", "No fresh supported device reliability counters were returned.",
            "This is common with USB flash drives/bridges; health cannot be proven from this sample.")
    if device["identity_quality"] != "reported_id":
        add("weak_identity", "INFO", "Device identity is session-local or ambiguous.",
            "Do not interpret this key as a verified physical device identity across sessions.")
    if device["volume_error"]:
        add("volume_metadata_incomplete", "INFO", device["volume_error"], "Retry if needed; no filesystem scan was performed.")
    # Even Windows 'Healthy' and zero error values are not integrity evidence.
    return result


def windows_scan(collect_reliability):
    """Return inventory + raw I/O counters; subprocess and counter failures separated."""
    if os.name != "nt":
        raise OSError("Windows Storage provider requires Windows.")
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
    if not exe.is_file():
        raise FileNotFoundError("Built-in Windows PowerShell not found.")
    command = ("$collectReliability = $true\n" if collect_reliability else
               "$collectReliability = $false\n") + SCRIPT
    encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")
    try:
        proc = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
                              capture_output=True, timeout=25, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise TimeoutError("Windows Storage inventory exceeded 25 seconds.") from None
    if proc.returncode:
        # Avoid leaking vendor paths or identifiers from stderr into the DB.
        raise RuntimeError(f"Get-Disk/Storage query failed (exit {proc.returncode}).")
    payload = json.loads(proc.stdout.decode("utf-8-sig"))
    if not isinstance(payload, dict) or not isinstance(payload.get("disks"), list):
        raise ValueError("Unexpected Windows Storage inventory response.")
    io, error = {}, None
    if payload["disks"]:
        try:
            import psutil
            raw = psutil.disk_io_counters(perdisk=True, nowrap=False) or {}
            io = {k.casefold(): {name: getattr(v, name, None) for name in COUNTERS}
                  for k,v in raw.items()}
        except Exception as exc:
            error = f"Disk I/O counters unavailable ({type(exc).__name__})."
    return {"disks": payload["disks"], "io": io, "io_error": error}


class ExternalDeviceAnalyzer:
    """Stateful pure-Python analyzer, independently testable without hardware."""
    def __init__(self):
        self.nonce = uuid.uuid4().hex
        self._seen = {}
        self._weak = {}
        self._io = {}
        self._reliability = {}
        self._stats = {}
        self._initialized = False
        self._gap = False

    def failed_scan(self):
        # Preserve connection baseline; don't turn a permission failure into unplug.
        self._io.clear()
        self._gap = True

    def analyze(self, payload, mono, stamp):
        rows = payload["disks"]
        if not isinstance(rows,list) or not all(isinstance(row,dict) for row in rows):
            raise ValueError("Invalid disk inventory.")
        rows = [r for r in rows if str(r.get("bus","")).casefold() in ("usb","7")]
        numbers = [disk_number(r.get("number")) for r in rows]
        if None in numbers or len(set(numbers)) != len(numbers):
            raise ValueError("Ambiguous or invalid USB disk numbers.")
        ids = []
        for row in rows:
            # Include reported model and capacity, reducing accidental joins.
            uid, serial = positive_id(row.get("unique_id")), positive_id(row.get("serial"))
            stable = uid or serial
            ids.append(digest(json.dumps([row.get("name"), row.get("size"), stable],
                                         ensure_ascii=False)) if stable else None)
        counts = Counter(ids)
        current, next_io, events, next_weak = {}, {}, [], {}
        for row, idx, candidate in zip(rows, numbers, ids):
            quality = "reported_id" if candidate and counts[candidate]==1 else "session_local"
            if quality=="reported_id":
                key=candidate
            else:
                # Never reconnect a weak identity after an observed removal.
                # Continuous same-slot presence is still only a best-effort match.
                fingerprint=(idx,row.get("name"),row.get("size"),candidate)
                key=self._weak.get(fingerprint) or digest(f"{self.nonce}:{uuid.uuid4().hex}")
                next_weak[fingerprint]=key
            d = {"device_id":key, "identity_quality":quality, "disk_number":idx,
                 "name":row.get("name") or "USB storage", "bus":"USB",
                 "capacity_bytes":number(row.get("size")), "partition_style":row.get("partition_style") or None,
                 "reported_health":health_label(row.get("health")),
                 "operational_status":row.get("operational") or [],
                 "is_offline":row.get("is_offline"), "is_read_only":row.get("is_read_only"),
                 "volumes":[normalize_volume(v) for v in row.get("volumes",[])],
                 "volume_error":row.get("volume_error"),
                 "reliability_attempted":bool(row.get("reliability_attempted")),
                 "reliability_error":row.get("reliability_error")}
            r = row.get("reliability") or {}
            d["reliability"] = {k:number(r.get(k)) for k in RELIABILITY_FIELDS}
            # Some providers return zero or sentinel values for unavailable fields.
            # Do not treat these as validated measurements or absence of errors.
            if d["reliability"]["temperature"] == 0 or (d["reliability"]["temperature"] or 0)>125:
                d["reliability"]["temperature"] = None
            if (d["reliability"]["wear"] or 0)>100:
                d["reliability"]["wear"] = None
            delta = {}
            prev = self._reliability.get(key) if key in self._seen and not self._gap else None
            if prev:
                for field in ("read_errors_uncorrected","write_errors_uncorrected"):
                    a,b=d["reliability"][field],prev.get(field)
                    if a is not None and b is not None and a>=b:
                        delta[field]=a-b
            if any(v is not None for v in d["reliability"].values()):
                self._reliability[key]=d["reliability"].copy()
            raw = payload.get("io",{}).get(f"physicaldrive{idx}")
            perf = {name:None for name in ("read_mib_s","write_mib_s","read_iops","write_iops",
                                           "read_ms_per_op","write_ms_per_op")}
            baseline = self._io.get(key)
            if isinstance(raw,dict):
                next_io[key]=(idx,mono,{n:number(raw.get(n)) for n in COUNTERS})
                if baseline and baseline[0]==idx and mono>baseline[1]:
                    elapsed=mono-baseline[1]
                    before, after=baseline[2],next_io[key][2]
                    diff={n:after[n]-before[n] if after[n] is not None and before[n] is not None and after[n]>=before[n] else None for n in COUNTERS}
                    for direction in ("read","write"):
                        b,c,t=(diff[direction+"_"+suffix] for suffix in ("bytes","count","time"))
                        perf[direction+"_mib_s"]=round(b/elapsed/MIB,3) if b is not None else None
                        perf[direction+"_iops"]=round(c/elapsed,3) if c is not None else None
                        perf[direction+"_ms_per_op"]=round(t/c,3) if t is not None and c else None
            # Observed activity only. Not a speed benchmark or health score.
            d["performance"] = perf
            d["performance_status"] = ("AVAILABLE" if all(perf[k] is not None for k in ("read_mib_s","write_mib_s"))
                                       else "PARTIAL" if any(v is not None for v in perf.values())
                                       else "BASELINE_OR_RESET" if raw is not None else "UNAVAILABLE")
            # Reset stats on unplug/reconnect; historical trends live in SQLite.
            stats = self._stats.setdefault(key, {})
            for metric, val in perf.items():
                if val is not None:
                    entry=stats.setdefault(metric,{"count":0,"sum":0.0,"max":0.0})
                    entry["count"]+=1
                    entry["sum"]+=val
                    entry["max"]=max(entry["max"],val)
            d["observed_statistics"]={k:{"count":v["count"],"avg":round(v["sum"]/v["count"],3),
                                               "peak":v["max"]} for k,v in stats.items()}
            d["findings"]=findings_for(d,delta)
            d["health_assessment"]="WARNING_REPORTED" if any(f["severity"]=="WARNING" for f in d["findings"]) else "INSUFFICIENT_EVIDENCE"
            current[key]=d
            if key not in self._seen:
                event_type="external_connected" if self._initialized else "external_present_at_start"
                events.append((event_type,{"device_id":key,"name":d["name"],"disk_number":idx,
                                          "identity_quality":quality,"observed_at":stamp,"after_scan_gap":self._gap}))
            if any(delta.values()):
                events.append(("external_error_counter_increase",{"device_id":key,"delta":delta,"observed_at":stamp}))
        for key,old in self._seen.items():
            if key not in current:
                events.append(("external_removed",{"device_id":key,"name":old["name"],
                                                   "disk_number":old["disk_number"],"observed_at":stamp,
                                                   "after_scan_gap":self._gap}))
                self._stats.pop(key,None)
                self._reliability.pop(key,None)
        # A failed scan must not compare old reliability counters across gap.
        if self._gap:
            self._reliability={k:d["reliability"].copy() for k,d in current.items()
                               if any(v is not None for v in d["reliability"].values())}
        self._seen=current
        self._weak=next_weak
        self._io=next_io
        self._initialized=True
        self._gap=False
        return {"version":"1.0","timestamp":stamp,"scope":"USB storage reported by Windows Storage",
                "total_devices":len(current),"devices":list(current.values()),
                "io_error":payload.get("io_error")}, events


class ExternalDeviceMonitor:
    """Optional eighth provider adapter. Existing Phase 09 and 10 files unchanged."""
    def __init__(self, interval=5, reliability_interval=60, scanner=windows_scan,
                 clock=time.monotonic):
        if not (math.isfinite(interval) and interval>0 and math.isfinite(reliability_interval) and reliability_interval>0):
            raise ValueError("Intervals must be positive finite numbers.")
        self.interval=interval
        self.reliability_interval=reliability_interval
        self.scanner=scanner
        self.clock=clock
        self.analyzer=ExternalDeviceAnalyzer()
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix="usb-scan")
        self.future=None
        self.next_due=0.0
        self.next_reliability=0.0
        self.last_attempt=None
        self.last_collected=None
        self.last_mono=None
        self.duration=None
        self.data=None
        self.status="NOT_COLLECTED"
        self.error=None
        self.attempts=0
        self.successes=0
        self.closed=False

    def _scan(self, reliability):
        start=self.clock()
        data=self.scanner(reliability)
        end=self.clock()
        return data,end,utc_now(),max(0,end-start)

    def poll(self):
        if self.closed:
            raise RuntimeError("ExternalDeviceMonitor is closed.")
        fresh=attempted=False
        events={}
        if self.future and self.future.done():
            attempted=True
            try:
                raw,mono,stamp,duration=self.future.result()
                data,changes=self.analyzer.analyze(raw,mono,stamp)
                self.data=data
                self.last_collected=stamp
                self.last_mono=mono
                self.duration=duration
                self.error=None
                self.status="DEGRADED" if (data["io_error"] or any(
                    d["volume_error"] or d["reliability_error"] or d["performance_status"] in ("UNAVAILABLE","PARTIAL")
                    for d in data["devices"])) else "OK"
                self.successes+=1
                fresh=True
                for kind,detail in changes:
                    events.setdefault(kind,[]).append(detail)
                if ("external_connected" in events or "external_present_at_start" in events) and any(
                    not d["reliability_attempted"] for d in data["devices"]):
                    self.next_reliability=self.clock()
            except Exception as exc:
                self.status="ERROR"
                self.error=f"{type(exc).__name__}: {exc}"
                self.analyzer.failed_scan()
            finally:
                self.future=None
                self.next_due=self.clock()+self.interval
        if self.future is None and self.clock()>=self.next_due:
            reliability=self.clock()>=self.next_reliability
            if reliability:
                self.next_reliability=self.clock()+self.reliability_interval
            self.last_attempt=utc_now()
            self.attempts+=1
            self.future=self.pool.submit(self._scan,reliability)
        age=None if self.last_mono is None else max(0,self.clock()-self.last_mono)
        stale=bool(self.data is not None and (self.status=="ERROR" or age>max(30,self.interval*3)))
        provider={"status":self.status,"fresh":fresh,"attempted":attempted,"stale":stale,
                  "collected_at":self.last_collected,"last_attempt_at":self.last_attempt,
                  "age_seconds":age,"interval_seconds":self.interval,
                  "duration_seconds":self.duration,"attempts":self.attempts,
                  "successful_samples":self.successes,"error":self.error,"data":deepcopy(self.data)}
        return provider,events

    def enrich(self,snapshot):
        provider,events=self.poll()
        result=dict(snapshot)
        result["providers"]=dict(snapshot["providers"],external_devices=provider)
        result["provider_counts"]={k:sum(p["status"]==k for p in result["providers"].values())
                                   for k in ("OK","DEGRADED","UNAVAILABLE","ERROR","NOT_COLLECTED")}
        merged=dict(snapshot.get("device_events") or {})
        merged.update(events)
        result["device_events"]=merged or None
        return result

    def close(self):
        if not self.closed:
            self.closed=True
            self.pool.shutdown(wait=True,cancel_futures=True)

    def __enter__(self):
        return self

    def __exit__(self,*args):
        self.close()
