
"""Incident-specific diagnostic report builder.

Transforms existing Crash Analyzer output into a detailed report.
Does not access databases, modify source data, or infer root causes.
"""
from __future__ import annotations

import json

from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


CONTEXT_CATEGORIES = {
    "eventlog_context",
    "planned_shutdown_context",
}


def build_incident_report(
    analysis_report: dict[str, Any],
    incident_id: str,
) -> dict[str, Any]:
    """Build a diagnostic report for one existing incident."""

    if not isinstance(analysis_report, dict):
        raise TypeError("analysis_report must be a dictionary")

    if not isinstance(incident_id, str) or not incident_id.strip():
        raise ValueError("incident_id must be a non-empty string")

    incidents = analysis_report.get("incidents")

    if not isinstance(incidents, list):
        raise ValueError("analysis_report has no valid incidents list")

    matches = [
        incident
        for incident in incidents
        if isinstance(incident, dict)
        and incident.get("incident_id") == incident_id
    ]

    if not matches:
        raise ValueError(f"Incident not found: {incident_id}")

    if len(matches) > 1:
        raise ValueError(f"Duplicate incident ID: {incident_id}")

    incident = matches[0]

    windows_events = incident.get("windows_events", [])
    timeline = incident.get("timeline", [])
    monitoring = incident.get("monitoring_context", {})
    assessment = incident.get("assessment", {})

    if not isinstance(windows_events, list):
        raise ValueError("Incident has an invalid windows_events field")

    if not isinstance(timeline, list):
        raise ValueError("Incident has an invalid timeline field")

    if not isinstance(monitoring, dict):
        raise ValueError("Incident has an invalid monitoring_context field")

    if not isinstance(assessment, dict):
        raise ValueError("Incident has an invalid assessment field")

    evidence_assessment = assessment.get("evidence", {})

    if not isinstance(evidence_assessment, dict):
        evidence_assessment = {}

    primary_evidence = []
    contextual_evidence = []

    for event in windows_events:
        if not isinstance(event, dict):
            continue

        record = deepcopy(event)

        if event.get("category") in CONTEXT_CATEGORIES:
            record["evidence_role"] = "context"
            contextual_evidence.append(record)
        else:
            record["evidence_role"] = "primary"
            primary_evidence.append(record)

    monitoring_evidence = {
        "sessions": deepcopy(monitoring.get("sessions", [])),
        "samples": deepcopy(monitoring.get("samples", [])),
        "metrics": deepcopy(monitoring.get("metrics", [])),
        "monitoring_events": deepcopy(
            monitoring.get("monitoring_events", [])
        ),
    }

    evidence_notes = incident.get("evidence_notes", [])
    recommendations = incident.get("recommendations", [])

    return {
        "schema_version": 1,
        "report_type": "incident_diagnostic_report",
        "report_metadata": {
            "generated_at_utc": datetime.now(
                timezone.utc
            ).isoformat(),
            "source_analyzer": analysis_report.get("analyzer"),
            "source_schema_version": analysis_report.get(
                "schema_version"
            ),
            "source_generated_at_utc": analysis_report.get(
                "generated_at_utc"
            ),
            "read_only": True,
        },
        "incident_overview": {
            "incident_id": incident["incident_id"],
            "incident_type": incident.get("incident_type"),
            "title": incident.get("title"),
            "summary": incident.get("summary"),
            "start_timestamp": incident.get("start_timestamp"),
            "start_utc": incident.get("start_utc"),
            "end_timestamp": incident.get("end_timestamp"),
            "end_utc": incident.get("end_utc"),
            "correlation_window_seconds": incident.get(
                "correlation_window_seconds"
            ),
            "classification_confidence": incident.get(
                "classification_confidence"
            ),
        },
        "confirmed_evidence": {
            "windows_event_count": len(primary_evidence),
            "records": primary_evidence,
        },
        "contextual_evidence": {
            "description": (
                "Contextual records provide chronology and are not "
                "treated as independent proof of the incident cause."
            ),
            "windows_event_count": len(contextual_evidence),
            "records": contextual_evidence,
        },
        "timeline": deepcopy(timeline),
        "monitoring_evidence": monitoring_evidence,
        "diagnostic_assessment": {
            "assessment": deepcopy(assessment),
            "root_cause_assessment": incident.get(
                "root_cause_assessment"
            ),
            "root_cause_confidence": incident.get(
                "root_cause_confidence"
            ),
            "scope_note": incident.get("scope_note"),
        },
        "recommendations": {
            "classification": "suggestions",
            "items": deepcopy(recommendations),
        },
        "evidence_gaps": {
            "notes": deepcopy(evidence_notes),
            "coverage": evidence_assessment.get("coverage"),
        },
        "source_databases": deepcopy(
            analysis_report.get("source_databases", {})
        ),
        "analysis_limitations": deepcopy(
            analysis_report.get("limitations", [])
        ),
    }


def save_incident_report(
    report: dict[str, Any],
    destination: str | Path,
    automatic: bool = False,
    now: datetime | None = None,
) -> Path:
    """Save an incident report without overwriting existing files."""

    if not isinstance(report, dict):
        raise TypeError("report must be a dictionary")

    dest = Path(destination)

    if automatic:
        dest.mkdir(parents=True, exist_ok=True)

        timestamp = now or datetime.now().astimezone()

        stamp = timestamp.strftime("%Y%m%d_%H%M%S")
        stem = f"incident_diagnostic_report_{stamp}"

    elif dest.suffix.lower() != ".json":
        raise ValueError("Choose a .json file.")

    data = (
        json.dumps(
            report,
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
        )
        + "\n"
    )

    for index in range(1000):
        suffix = "" if not index else f"_{index:02d}"

        path = (
            dest / f"{stem}{suffix}.json"
            if automatic
            else dest
        )

        try:
            stream = path.open("x", encoding="utf-8")
        except FileExistsError:
            if automatic:
                continue
            raise

        with stream:
            stream.write(data)

        return path

    raise FileExistsError(
        "Could not allocate a unique export name. "
        "Retry in another second."
    )
