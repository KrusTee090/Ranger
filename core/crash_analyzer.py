
"""Read-only crash and incident correlation for PC Health Monitor.

The analyzer reads the existing Windows Event Log and monitoring SQLite
stores. It never creates tables, changes rows, or claims that temporal
correlation proves causation.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

DEFAULT_WINDOW_SECONDS = 120.0
MAX_EVENTS_PER_INCIDENT = 100
MAX_METRICS_PER_INCIDENT = 300


def _event_category(row: dict[str, Any]) -> tuple[str, str, str] | None:
    channel = str(row.get("channel") or "")
    provider = str(row.get("provider") or "")
    event_id = int(row.get("event_id") or 0)
    p = provider.casefold()

    if channel == "Application" and event_id == 1000:
        return (
            "application_crash",
            "Application fault",
            "Windows recorded an application fault. Structured evidence may "
            "include the executable, faulting module, exception code, and "
            "process identity.",
        )

    if channel == "Application" and event_id == 1002:
        return (
            "application_hang",
            "Application hang",
            "Windows recorded an application that stopped responding.",
        )

    if channel == "Application" and event_id == 1001 and (
        "wer" in p or "windows error reporting" in p
    ):
        return (
            "application_report",
            "Windows Error Reporting record",
            "Windows recorded an error report. This record alone does not "
            "establish the underlying cause.",
        )

    if channel == "System" and event_id == 1001 and (
        "bugcheck" in p or "wer-systemerrorreporting" in p
        or "systemerrorreporting" in p
    ):
        return (
            "bugcheck",
            "Windows bugcheck report",
            "Windows recorded a bugcheck report. A dump and bugcheck details "
            "are needed for deeper diagnosis.",
        )

    if channel == "System" and event_id == 41 and "kernel-power" in p:
        return (
            "unexpected_shutdown",
            "Unexpected shutdown / restart",
            "Windows detected that the previous shutdown was not clean. "
            "This does not prove a power-supply fault.",
        )

    if channel == "System" and event_id == 6008 and (
        "eventlog" in p or p == ""
    ):
        return (
            "unexpected_shutdown",
            "Unexpected previous shutdown",
            "The Event Log service recorded an unexpected previous shutdown; "
            "its timestamp may be later than the interruption.",
        )

    if channel == "System" and event_id == 1074 and (
        "user32" in p or p == ""
    ):
        return (
            "planned_shutdown_context",
            "Requested shutdown / restart",
            "Windows recorded a process or user requesting shutdown or restart.",
        )

    if channel == "System" and event_id in (6005, 6006) and (
        "eventlog" in p or p == ""
    ):
        return (
            "eventlog_context",
            "Event Log service lifecycle",
            "The Event Log service started or stopped. This is timeline "
            "context, not proof of a crash.",
        )

    if channel == "System" and event_id in (7, 153, 157):
        titles = {
            7: "Disk bad-block report",
            153: "Disk I/O retry",
            157: "Disk surprise removal",
        }
        return (
            "storage_warning",
            titles[event_id],
            "Windows recorded a storage-related warning. Correlation does "
            "not identify a failed drive by itself.",
        )

    if channel == "System" and event_id == 129 and any(
        x in p for x in ("storahci", "stornvme", "iastor", "storport")
    ):
        return (
            "storage_reset",
            "Storage device/controller reset",
            "A storage stack provider recorded a reset. Further device and "
            "driver evidence is required.",
        )

    if channel == "System" and event_id in (55, 98) and "ntfs" in p:
        return (
            "filesystem_warning",
            "Filesystem warning",
            "Windows recorded an NTFS-related warning.",
        )

    if channel == "System" and event_id in (1, 17, 18, 19, 20, 46, 47) and "whea" in p:
        return (
            "hardware_warning",
            "Hardware error record",
            "WHEA recorded a hardware-related event. The event details are "
            "needed to identify the component or severity.",
        )

    if channel == "System" and event_id == 4101 and "display" in p:
        return (
            "display_recovery",
            "Display driver recovery",
            "Windows recorded a display driver timeout/recovery event.",
        )

    if channel == "System" and event_id == 219 and "kernel-pnp" in p:
        return (
            "driver_warning",
            "Driver/device initialization warning",
            "Windows recorded a Kernel-PnP driver or device initialization issue.",
        )

    return None


def _connect_readonly(path: str | os.PathLike[str]) -> sqlite3.Connection:
    absolute = os.path.abspath(os.fspath(path))

    if not os.path.isfile(absolute):
        raise FileNotFoundError(absolute)

    uri = Path(absolute).as_uri() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _decode_json(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback

    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return fallback


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None

    try:
        return datetime.fromtimestamp(
            float(ts), tz=timezone.utc
        ).isoformat()
    except (OverflowError, OSError, TypeError, ValueError):
        return None


def _load_events(
    conn: sqlite3.Connection,
    since: float | None,
    until: float | None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT channel, record_id, provider, event_id,
               source_time, level, occurred_at, evidence
        FROM win_events
    """

    clauses: list[str] = []
    params: list[Any] = []

    if since is not None:
        clauses.append("occurred_at >= ?")
        params.append(since)

    if until is not None:
        clauses.append("occurred_at <= ?")
        params.append(until)

    if clauses:
        sql += " WHERE " + " AND ".join(clauses)

    sql += " ORDER BY occurred_at ASC"

    return [
        dict(row)
        for row in conn.execute(sql, params)
    ]


def _load_monitoring(
    conn: sqlite3.Connection,
    start: float,
    end: float,
) -> dict[str, Any]:
    """Load monitoring sessions and observations overlapping a time window."""

    sessions = [
        dict(row)
        for row in conn.execute(
            """
            SELECT id, started_at, ended_at, mode, administrator,
                   engine_version, end_reason
            FROM sessions
            WHERE started_at <= ?
              AND (ended_at IS NULL OR ended_at >= ?)
            ORDER BY started_at
            """,
            (end, start),
        )
    ]

    result_sessions = []
    metrics_out: list[dict[str, Any]] = []
    events_out: list[dict[str, Any]] = []
    samples_out: list[dict[str, Any]] = []

    for session in sessions:
        sid = session["id"]

        result_sessions.append({
            "id": sid,
            "started_at": session["started_at"],
            "started_at_utc": _iso(session["started_at"]),
            "ended_at": session["ended_at"],
            "ended_at_utc": _iso(session["ended_at"]),
            "mode": session["mode"],
            "administrator": bool(session["administrator"]),
            "engine_version": session["engine_version"],
            "end_reason": session["end_reason"],
        })

        for row in conn.execute(
            """
            SELECT sequence, provider, collected_at, status, payload
            FROM samples
            WHERE session_id = ?
              AND collected_at BETWEEN ? AND ?
            ORDER BY collected_at
            LIMIT ?
            """,
            (sid, start, end, MAX_METRICS_PER_INCIDENT),
        ):
            payload = _decode_json(row["payload"], {})

            samples_out.append({
                "session_id": sid,
                "sequence": row["sequence"],
                "provider": row["provider"],
                "collected_at": row["collected_at"],
                "collected_at_utc": _iso(row["collected_at"]),
                "status": row["status"],
                "payload": payload,
            })

        for row in conn.execute(
            """
            SELECT sequence, provider, name, collected_at, value, unit
            FROM metrics
            WHERE session_id = ?
              AND collected_at BETWEEN ? AND ?
            ORDER BY collected_at
            LIMIT ?
            """,
            (sid, start, end, MAX_METRICS_PER_INCIDENT),
        ):
            metrics_out.append({
                "session_id": sid,
                **dict(row),
                "collected_at_utc": _iso(row["collected_at"]),
            })

        for row in conn.execute(
            """
            SELECT sequence, occurred_at, kind, detail
            FROM events
            WHERE session_id = ?
              AND occurred_at BETWEEN ? AND ?
            ORDER BY occurred_at
            LIMIT ?
            """,
            (sid, start, end, MAX_EVENTS_PER_INCIDENT),
        ):
            events_out.append({
                "session_id": sid,
                "sequence": row["sequence"],
                "occurred_at": row["occurred_at"],
                "occurred_at_utc": _iso(row["occurred_at"]),
                "kind": row["kind"],
                "detail": _decode_json(row["detail"], row["detail"]),
            })

    return {
        "sessions": result_sessions,
        "samples": samples_out,
        "metrics": metrics_out,
        "monitoring_events": events_out,
    }


def _build_incident_timeline(
    windows_events: list[dict[str, Any]],
    monitoring: dict[str, Any],
) -> list[dict[str, Any]]:
    """Build a unified chronological timeline from existing evidence."""

    timeline: list[dict[str, Any]] = []

    # Windows Event Log records
    for event in windows_events:
        timestamp = float(event["occurred_at"])

        timeline.append({
            "timestamp": timestamp,
            "timestamp_utc": _iso(timestamp),
            "source": "windows_event_log",
            "event_type": event["category"],
            "title": event["title"],
            "description": event["explanation"],
            "details": {
                "channel": event["channel"],
                "provider": event["provider"],
                "event_id": event["event_id"],
                "record_id": event["record_id"],
                "level": event["level"],
                "evidence": event["evidence_data"],
            },
        })

    # Monitoring sensor collection samples
    for sample in monitoring["samples"]:
        timestamp = float(sample["collected_at"])

        timeline.append({
            "timestamp": timestamp,
            "timestamp_utc": _iso(timestamp),
            "source": "monitoring",
            "event_type": "sensor_sample",
            "title": f"Sensor collection: {sample['provider']}",
            "description": (
                f"Monitoring collection completed with status "
                f"{sample['status']}."
            ),
            "details": {
                "session_id": sample["session_id"],
                "sequence": sample["sequence"],
                "provider": sample["provider"],
                "status": sample["status"],
                "payload": sample["payload"],
            },
        })

    # Individual monitoring metrics
    for metric in monitoring["metrics"]:
        timestamp = float(metric["collected_at"])

        timeline.append({
            "timestamp": timestamp,
            "timestamp_utc": _iso(timestamp),
            "source": "monitoring",
            "event_type": "metric",
            "title": f"Metric: {metric['name']}",
            "description": (
                f"{metric['name']} recorded "
                f"{metric['value']} {metric['unit']}."
            ),
            "details": {
                "session_id": metric["session_id"],
                "sequence": metric["sequence"],
                "provider": metric["provider"],
                "name": metric["name"],
                "value": metric["value"],
                "unit": metric["unit"],
            },
        })

    # Monitoring lifecycle and process events
    for event in monitoring["monitoring_events"]:
        timestamp = float(event["occurred_at"])

        timeline.append({
            "timestamp": timestamp,
            "timestamp_utc": _iso(timestamp),
            "source": "monitoring",
            "event_type": "monitoring_event",
            "title": f"Monitoring event: {event['kind']}",
            "description": (
                f"Monitoring recorded event: {event['kind']}."
            ),
            "details": {
                "session_id": event["session_id"],
                "sequence": event["sequence"],
                "kind": event["kind"],
                "detail": event["detail"],
            },
        })

    # Chronological ordering with deterministic tie-breaking
    timeline.sort(
        key=lambda item: (
            item["timestamp"],
            item["source"],
            item["event_type"],
            item["title"],
        )
    )

    return timeline


def _application_process_key(
    event: dict[str, Any],
) -> tuple[Any, ...]:
    """Build a stable process-instance key from approved event evidence."""

    evidence = event.get("evidence_data")

    if not isinstance(evidence, dict):
        evidence = {}

    app = evidence.get("application_name")
    pid = evidence.get("process_id")
    created = evidence.get("process_creation_time")

    if all(
        isinstance(value, str) and value.strip()
        for value in (app, pid, created)
    ):
        return (
            "process",
            app.strip().casefold(),
            pid.strip().casefold(),
            created.strip().casefold(),
        )

    # Incomplete process identity: retain this record independently.
    return (
        "record",
        event.get("channel"),
        event.get("record_id"),
        event.get("source_time"),
    )


def _cluster_events(
    events: list[dict[str, Any]],
    window: float,
) -> list[list[dict[str, Any]]]:
    """Group application faults by process; other events by time."""

    process_groups: dict[
        tuple[Any, ...], list[dict[str, Any]]
    ] = defaultdict(list)

    ordinary_events: list[dict[str, Any]] = []

    context_categories = {
        "eventlog_context",
        "planned_shutdown_context",
    }

    for event in events:
        category = event["category"]

        if category in context_categories:
            continue

        if category == "application_crash":
            process_groups[_application_process_key(event)].append(event)
        else:
            ordinary_events.append(event)

    clusters = list(process_groups.values())

    ordinary_clusters: list[list[dict[str, Any]]] = []

    for event in ordinary_events:
        ts = float(event["occurred_at"])

        if (
            not ordinary_clusters
            or ts - float(ordinary_clusters[-1][-1]["occurred_at"]) > window
        ):
            ordinary_clusters.append([event])
        else:
            ordinary_clusters[-1].append(event)

    clusters.extend(ordinary_clusters)

    clusters.sort(
        key=lambda group: min(
            float(event["occurred_at"]) for event in group
        )
    )

    return clusters


def _attach_context_events(
    clusters: list[list[dict[str, Any]]],
    context_events: list[dict[str, Any]],
    window: float,
) -> list[list[dict[str, Any]]]:
    """Attach nearby lifecycle/shutdown-request records to primary incidents."""

    attached = [list(group) for group in clusters]

    for context in context_events:
        ts = float(context["occurred_at"])
        best_index = None
        best_distance = None

        for index, group in enumerate(attached):
            start = min(
                float(event["occurred_at"]) for event in group
            )
            end = max(
                float(event["occurred_at"]) for event in group
            )

            if ts < start:
                distance = start - ts
            elif ts > end:
                distance = ts - end
            else:
                distance = 0.0

            if distance <= window and (
                best_distance is None or distance < best_distance
            ):
                best_index = index
                best_distance = distance

        if best_index is not None:
            attached[best_index].append(context)

    for group in attached:
        group.sort(
            key=lambda event: float(event["occurred_at"])
        )

    return attached


def _incident_title(kind: str) -> str:
    return {
        "bugcheck": "Windows bugcheck detected",
        "unexpected_shutdown": "Unexpected shutdown detected",
        "application_crash": "Application crash record detected",
        "application_hang": "Application hang record detected",
        "application_report": "Windows error report detected",
        "storage_related": "Storage-related event detected",
        "hardware_warning": "Hardware warning recorded",
        "display_driver_recovery": "Display driver recovery recorded",
        "planned_shutdown_context": "Shutdown request recorded",
        "eventlog_context": "Event Log service activity recorded",
        "driver_warning": "Driver/device warning recorded",
    }.get(kind, "System event requiring review")


def _incident_summary(kind: str) -> str:
    return {
        "bugcheck": (
            "A Windows bugcheck report is present. This confirms a bugcheck "
            "was reported, not which component caused it."
        ),
        "unexpected_shutdown": (
            "Windows recorded an unclean shutdown. The underlying interruption "
            "is not identifiable from this event alone."
        ),
        "application_crash": (
            "Windows recorded an application fault. Process and exception "
            "metadata may be available, but the underlying root cause "
            "requires additional diagnostic evidence."
        ),
        "application_hang": (
            "Windows recorded an application hang. The stored record does "
            "not establish why the application stopped responding."
        ),
        "storage_related": (
            "One or more storage-related Windows events were recorded near "
            "this time. The affected device and underlying cause require "
            "further evidence."
        ),
        "hardware_warning": (
            "A WHEA hardware-related event was recorded. The available "
            "record does not establish a failed component."
        ),
        "display_driver_recovery": (
            "Windows recorded a display driver recovery event. This does "
            "not by itself prove a GPU hardware fault."
        ),
    }.get(
        kind,
        "A recognized Windows event was recorded. Review the supporting "
        "records before drawing conclusions.",
    )


def _recommendations(kind: str) -> list[str]:
    common = [
        "Review the full Windows event details around this timestamp.",
        "Compare with additional incidents before concluding that a component is faulty.",
    ]

    specific = {
        "bugcheck": [
            "Check whether a crash dump and bugcheck parameters are available.",
            "Compare the bugcheck code and timestamp with driver or hardware events.",
        ],
        "unexpected_shutdown": [
            "Check events immediately before the shutdown, including BugCheck and storage/hardware records.",
            "Do not treat Kernel-Power 41 alone as proof of a PSU problem.",
        ],
        "application_crash": [
            "Compare the exception code, faulting module, and fault offset across repeated incidents.",
            "Use process creation time as well as PID when comparing process instances.",
            "Do not identify the faulting module as the root cause without supporting diagnostic evidence.",
        ],
        "application_hang": [
            "Inspect the application and Windows Error Reporting details for the affected process.",
            "Check whether the hang is isolated or repeats under the same workload.",
        ],
        "storage_related": [
            "Review the event message for the device/controller identifier.",
            "Check the drive's SMART and storage health history before replacing hardware.",
        ],
        "hardware_warning": [
            "Inspect the complete WHEA event details and any reported component/bus information.",
            "Look for repeated events with matching identifiers before diagnosing hardware.",
        ],
        "display_driver_recovery": [
            "Review display-driver and application events at the same time.",
            "Check driver version and recurrence; do not infer GPU failure from this event alone.",
        ],
    }

    return specific.get(kind, []) + common


def _incident_assessment(
    kind: str,
    classification_confidence: str,
    primary_events: list[dict[str, Any]],
    monitoring: dict[str, Any],
) -> dict[str, Any]:
    """Build a cautious, deterministic assessment from available evidence."""

    structured_count = sum(
        1
        for event in primary_events
        if isinstance(event.get("evidence_data"), dict)
        and bool(event["evidence_data"])
    )

    session_count = len(monitoring.get("sessions", []))
    metric_count = len(monitoring.get("metrics", []))
    monitoring_event_count = len(
        monitoring.get("monitoring_events", [])
    )

    if classification_confidence == "high":
        classification_basis = (
            "A directly recognized Windows event category identifies "
            "this incident type. This confidence applies to classification, "
            "not to the underlying cause."
        )
    elif classification_confidence == "moderate":
        classification_basis = (
            "Multiple primary Windows event records were grouped into "
            "this incident. Their relationship is based on the configured "
            "correlation rules."
        )
    else:
        classification_basis = (
            "The incident is based on a recognized event record without "
            "additional primary records supporting the classification."
        )

    if (
        structured_count == 0
        and session_count == 0
        and metric_count == 0
        and monitoring_event_count == 0
    ):
        coverage = "limited"
    else:
        coverage = "partial"

    root_cause_explanations = {
        "bugcheck": (
            "A bugcheck was reported, but the available records do not "
            "establish which component or condition caused it."
        ),
        "unexpected_shutdown": (
            "An unclean shutdown was recorded, but the available evidence "
            "does not identify the underlying interruption."
        ),
        "application_crash": (
            "An application fault was recorded. Process and exception "
            "metadata can help identify the affected process, but do not "
            "establish why it crashed."
        ),
        "application_hang": (
            "An application hang was recorded, but the available records "
            "do not establish why the application stopped responding."
        ),
        "storage_related": (
            "Storage-related events were recorded, but the available "
            "evidence does not establish a failed device or component."
        ),
        "hardware_warning": (
            "A hardware-related warning was recorded, but the available "
            "evidence does not establish a failed component."
        ),
        "display_driver_recovery": (
            "A display driver recovery was recorded, but the available "
            "evidence does not establish whether the underlying issue "
            "was software, driver, or hardware related."
        ),
    }

    return {
        "classification": {
            "confidence": classification_confidence,
            "basis": classification_basis,
        },
        "evidence": {
            "coverage": coverage,
            "windows_event_count": len(primary_events),
            "structured_evidence_count": structured_count,
            "monitoring_session_count": session_count,
            "metric_sample_count": metric_count,
            "monitoring_event_count": monitoring_event_count,
        },
        "root_cause": {
            "status": "not_established",
            "explanation": root_cause_explanations.get(
                kind,
                "The available records identify a recognized event, "
                "but do not establish its underlying cause.",
            ),
        },
    }


def analyze(
    event_db_path: str | os.PathLike[str],
    monitoring_db_path: str | os.PathLike[str],
    *,
    window_seconds: float = DEFAULT_WINDOW_SECONDS,
    since: float | None = None,
    until: float | None = None,
) -> dict[str, Any]:
    """Return a read-only incident report from the two existing SQLite stores.

    ``since`` and ``until`` are Unix timestamps. ``window_seconds`` is applied
    around each incident when collecting monitoring context.
    """

    if (
        isinstance(window_seconds, bool)
        or not isinstance(window_seconds, (int, float))
        or not math.isfinite(window_seconds)
        or window_seconds <= 0
    ):
        raise ValueError("window_seconds must be a positive finite number")

    if since is not None and (
        isinstance(since, bool)
        or not isinstance(since, (int, float))
        or not math.isfinite(since)
    ):
        raise ValueError("since must be a finite Unix timestamp")

    if until is not None and (
        isinstance(until, bool)
        or not isinstance(until, (int, float))
        or not math.isfinite(until)
    ):
        raise ValueError("until must be a finite Unix timestamp")

    if since is not None and until is not None and since > until:
        raise ValueError("since must not be later than until")

    event_conn: sqlite3.Connection | None = None
    monitoring_conn: sqlite3.Connection | None = None

    try:
        event_conn = _connect_readonly(event_db_path)
        monitoring_conn = _connect_readonly(monitoring_db_path)

        raw_events = _load_events(event_conn, since, until)

        recognized = []

        for row in raw_events:
            classification = _event_category(row)

            if classification is None:
                continue

            category, title, explanation = classification

            recognized.append({
                **row,
                "category": category,
                "title": title,
                "explanation": explanation,
                "evidence_data": _decode_json(
                    row.get("evidence"), {}
                ),
            })

        context_categories = {
            "eventlog_context",
            "planned_shutdown_context",
        }

        context_events = [
            event for event in recognized
            if event["category"] in context_categories
        ]

        lifecycle_timeline = [
            {
                "channel": event["channel"],
                "record_id": event["record_id"],
                "provider": event["provider"],
                "event_id": event["event_id"],
                "source_time": event["source_time"],
                "occurred_at": event["occurred_at"],
                "category": event["category"],
                "title": event["title"],
                "explanation": event["explanation"],
            }
            for event in context_events
        ]

        lifecycle_timeline.sort(
            key=lambda event: (
                event["occurred_at"],
                event["record_id"],
            )
        )

        primary_events = [
            event for event in recognized
            if event["category"] not in context_categories
        ]

        clusters = _cluster_events(
            primary_events, float(window_seconds)
        )

        clusters = _attach_context_events(
            clusters,
            context_events,
            float(window_seconds),
        )

        incidents = []

        for index, cluster in enumerate(clusters, 1):
            primary_cluster = [
                event for event in cluster
                if event["category"] not in context_categories
            ]

            if not primary_cluster:
                continue

            first = min(
                float(event["occurred_at"])
                for event in primary_cluster
            )

            last = max(
                float(event["occurred_at"])
                for event in primary_cluster
            )

            monitoring = _load_monitoring(
                monitoring_conn,
                first - float(window_seconds),
                last + float(window_seconds),
            )

            categories = sorted({
                event["category"]
                for event in primary_cluster
            })

            if "bugcheck" in categories:
                incident_type = "bugcheck"
            elif "unexpected_shutdown" in categories:
                incident_type = "unexpected_shutdown"
            elif "application_crash" in categories:
                incident_type = "application_crash"
            elif "application_hang" in categories:
                incident_type = "application_hang"
            elif (
                "storage_reset" in categories
                or "storage_warning" in categories
                or "filesystem_warning" in categories
            ):
                incident_type = "storage_related"
            elif "hardware_warning" in categories:
                incident_type = "hardware_warning"
            elif "display_recovery" in categories:
                incident_type = "display_driver_recovery"
            else:
                incident_type = categories[0]

            direct = any(category in categories for category in (
                "bugcheck",
                "application_crash",
                "application_hang",
                "unexpected_shutdown",
            ))

            classification_confidence = (
                "high"
                if direct
                else "moderate"
                if len(primary_cluster) > 1
                else "low"
            )

            evidence_notes = []

            if not monitoring["sessions"]:
                evidence_notes.append(
                    "No monitoring session overlaps the correlation window."
                )

            if not monitoring["metrics"]:
                evidence_notes.append(
                    "No metric samples are available in the correlation window."
                )

            if all(
                not event["evidence_data"]
                for event in primary_cluster
            ):
                evidence_notes.append(
                    "The selected Windows event records contain no "
                    "structured evidence fields."
                )

            if incident_type == "application_crash":
                app_evidence = [
                    event["evidence_data"]
                    for event in primary_cluster
                    if event["category"] == "application_crash"
                    and isinstance(event["evidence_data"], dict)
                ]

                if app_evidence and all(
                    evidence.get("application_name")
                    and evidence.get("exception_code")
                    for evidence in app_evidence
                ):
                    evidence_notes.append(
                        "Application name and exception metadata were "
                        "recovered from the original Windows event records."
                    )
                else:
                    evidence_notes.append(
                        "Some application fault records lack complete "
                        "structured process or exception metadata."
                    )

                if any(
                    evidence.get("faulting_module")
                    for evidence in app_evidence
                ):
                    evidence_notes.append(
                        "A faulting module is recorded, but this alone does "
                        "not prove that the module caused the crash."
                    )

            if "unexpected_shutdown" in categories:
                evidence_notes.append(
                    "Unexpected shutdown records do not identify whether "
                    "power loss, reset, system failure, or another "
                    "interruption occurred."
                )

            attached_context = [
                event for event in cluster
                if event["category"] in context_categories
            ]

            if attached_context:
                evidence_notes.append(
                    "Nearby shutdown-request and Event Log lifecycle records "
                    "are included as timeline context, not standalone incidents."
                )

            title = _incident_title(incident_type)
            summary = _incident_summary(incident_type)

            if incident_type == "application_crash":
                app_names = sorted({
                    str(event["evidence_data"].get("application_name"))
                    for event in primary_cluster
                    if isinstance(event["evidence_data"], dict)
                    and event["evidence_data"].get("application_name")
                })

                if app_names:
                    title = f"Application crash: {', '.join(app_names)}"

                summary = (
                    f"Windows recorded {len(primary_cluster)} application "
                    "fault event(s) for this process instance. Records are "
                    "grouped by application name, process ID, and process "
                    "creation time. This identifies a process-level incident, "
                    "not the underlying root cause."
                )

            incident_windows_events = [
                {
                    key: event[key]
                    for key in (
                        "channel",
                        "record_id",
                        "provider",
                        "event_id",
                        "source_time",
                        "level",
                        "occurred_at",
                        "category",
                        "title",
                        "explanation",
                        "evidence_data",
                    )
                }
                for event in cluster[:MAX_EVENTS_PER_INCIDENT]
            ]

            incident_timeline = _build_incident_timeline(
                incident_windows_events,
                monitoring,
            )

            incidents.append({
                "incident_id": f"INC-{index:04d}",
                "incident_type": incident_type,
                "title": title,
                "start_timestamp": first,
                "start_utc": _iso(first),
                "end_timestamp": last,
                "end_utc": _iso(last),
                "correlation_window_seconds": float(window_seconds),
                "classification_confidence": classification_confidence,
                "root_cause_assessment": "undetermined",
                "root_cause_confidence": "not_established",
                "assessment": _incident_assessment(
                    incident_type,
                    classification_confidence,
                    primary_cluster,
                    monitoring,
                ),
                "summary": summary,
                "windows_events": incident_windows_events,
                "timeline": incident_timeline,
                "monitoring_context": monitoring,
                "evidence_notes": evidence_notes,
                "recommendations": _recommendations(incident_type),
                "scope_note": (
                    "Time proximity is correlation only. Monitoring "
                    "observations and Windows events do not prove causation."
                ),
            })

    finally:
        if monitoring_conn is not None:
            monitoring_conn.close()

        if event_conn is not None:
            event_conn.close()

    return {
        "schema_version": 1,
        "analyzer": "PC Health Monitor Crash Analyzer",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "read_only": True,
        "source_databases": {
            "windows_events": os.path.abspath(
                os.fspath(event_db_path)
            ),
            "monitoring": os.path.abspath(
                os.fspath(monitoring_db_path)
            ),
        },
        "filters": {
            "since": since,
            "until": until,
            "window_seconds": float(window_seconds),
        },
        "recognized_event_count": len(recognized),
        "incident_count": len(incidents),
        "incidents": incidents,
        "lifecycle_timeline_count": len(lifecycle_timeline),
        "lifecycle_timeline": lifecycle_timeline,
        "limitations": [
            "Only records retained in the two source databases can be analyzed.",
            "Raw Windows event XML, message text, and crash dumps are not read by this module.",
            "Process-aware grouping requires application name, process ID, and process creation time.",
            "Incomplete process identity causes application fault records to remain separate.",
            "A monitoring session that did not overlap the incident window cannot provide telemetry for that incident.",
            "Temporal proximity does not establish causation.",
            "Lifecycle timeline records provide system chronology and are not proof of a relationship with any application incident.",
            "A faulting module identifies the module recorded by Windows, not necessarily the root cause.",
        ],
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(
        description="Read-only PC Health Monitor crash correlation"
    )

    parser.add_argument("--events", default="data/windows_events.db")
    parser.add_argument("--monitoring", default="data/monitoring.db")
    parser.add_argument("--window", type=float, default=DEFAULT_WINDOW_SECONDS)
    parser.add_argument("--since", type=float)
    parser.add_argument("--until", type=float)
    parser.add_argument("--output", default="data/crash_analysis_report.json")

    args = parser.parse_args()

    report = analyze(
        args.events,
        args.monitoring,
        window_seconds=args.window,
        since=args.since,
        until=args.until,
    )

    output = os.path.abspath(args.output)

    with open(output, "x", encoding="utf-8") as file:
        json.dump(report, file, indent=2, ensure_ascii=False)

    print(f"Incidents: {report['incident_count']}")
    print(f"Recognized event records: {report['recognized_event_count']}")
    print(f"Report saved: {output}")
