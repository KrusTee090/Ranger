"""Deterministic, read-only subsystem health evaluation."""

from __future__ import annotations

from datetime import datetime, timezone
from math import isfinite
from typing import Any, Mapping

from core.health_rules import (
    POLICY_VERSION,
    DEFAULT_THRESHOLDS,
    HEALTHY,
    WARNING,
    CRITICAL,
    INSUFFICIENT_DATA,
    NOT_EVALUATED,
    RULE_IDS,
)


EVALUATOR_VERSION = "1.0"

_STATUS_RANK = {
    HEALTHY: 0,
    INSUFFICIENT_DATA: 1,
    NOT_EVALUATED: 1,
    WARNING: 2,
    CRITICAL: 3,
}


def _number(value: Any) -> bool:
    return (
        type(value) in (int, float)
        and isfinite(value)
    )


def _status_from_value(
    value: float,
    thresholds: Mapping[str, Any],
) -> str:
    if value >= thresholds["critical"]:
        return CRITICAL
    if value >= thresholds["warning"]:
        return WARNING
    return HEALTHY


def _worst_status(statuses: list[str]) -> str:
    if not statuses:
        return INSUFFICIENT_DATA
    return max(statuses, key=lambda item: _STATUS_RANK[item])


def _thresholds(
    overrides: Mapping[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    result = {
        key: dict(value)
        for key, value in DEFAULT_THRESHOLDS.items()
    }

    if overrides is None:
        return result

    if not isinstance(overrides, Mapping):
        raise TypeError("thresholds must be a mapping")

    for name, values in overrides.items():
        if name not in result:
            raise ValueError(f"Unknown threshold: {name}")
        if not isinstance(values, Mapping):
            raise TypeError(f"Threshold {name} must be a mapping")

        updated = dict(result[name])

        for level in ("warning", "critical"):
            if level in values:
                value = values[level]
                if not _number(value) or value < 0:
                    raise ValueError(
                        f"{name}.{level} must be a finite non-negative number"
                    )
                updated[level] = float(value)

        if updated["warning"] >= updated["critical"]:
            raise ValueError(
                f"{name}: warning must be lower than critical"
            )

        result[name] = updated

    return result


def _metric_value(metric: Any) -> float | None:
    if not isinstance(metric, Mapping):
        return None

    if metric.get("available") is not True:
        return None

    if metric.get("eligible_for_current_assessment") is not True:
        return None

    value = metric.get("value")
    return float(value) if _number(value) else None


def _finding(
    *,
    rule_id: str,
    subsystem: str,
    severity: str,
    title: str,
    message: str,
    observed_value: Any,
    threshold: Any,
    evidence: list[dict[str, Any]],
    recommendations: list[str] | None = None,
    limitations: list[str] | None = None,
    source: str | None = None,
) -> dict[str, Any]:
    return {
        "rule_id": rule_id,
        "subsystem": subsystem,
        "severity": severity.upper(),
        "status": severity.lower(),
        "title": title,
        "message": message,
        "observed_value": observed_value,
        "threshold": threshold,
        "evidence": evidence,
        "recommendations": recommendations or [],
        "limitations": limitations or [],
        "source": source,
    }


def _provider_evidence(snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
    providers = snapshot.get("providers", {})
    if not isinstance(providers, Mapping):
        return []

    result = []
    for name, provider in providers.items():
        if not isinstance(provider, Mapping):
            continue
        result.append({
            "provider": name,
            "status": provider.get("status"),
            "fresh": provider.get("fresh"),
            "stale": provider.get("stale"),
            "age_seconds": provider.get("age_seconds"),
            "eligible_for_current_assessment": provider.get(
                "eligible_for_current_assessment"
            ),
        })
    return result


def _subsystem(
    status: str,
    findings: list[dict[str, Any]] | None = None,
    evidence: list[dict[str, Any]] | None = None,
    limitations: list[str] | None = None,
    coverage: str = "unknown",
) -> dict[str, Any]:
    return {
        "status": status,
        "coverage": coverage,
        "findings": findings or [],
        "evidence": evidence or [],
        "limitations": limitations or [],
    }


def _evaluate_threshold_metric(
    *,
    subsystem: str,
    metric_name: str,
    metric: Any,
    rule_id: str,
    title: str,
    thresholds: Mapping[str, Any],
    source: str,
) -> tuple[str, dict[str, Any] | None, dict[str, Any] | None]:
    value = _metric_value(metric)

    if value is None:
        return INSUFFICIENT_DATA, None, None

    status = _status_from_value(value, thresholds)
    evidence = {
        "metric": metric_name,
        "value": value,
        "unit": thresholds.get("unit"),
        "collected_at": metric.get("collected_at"),
        "source": metric.get("source") or source,
    }

    finding = None
    if status in (WARNING, CRITICAL):
        finding = _finding(
            rule_id=rule_id,
            subsystem=subsystem,
            severity=status,
            title=title,
            message=(
                f"{metric_name} measured {value:g}{thresholds.get('unit', '')}; "
                f"{status.lower()} threshold is "
                f"{thresholds[status.lower()]:g}{thresholds.get('unit', '')}."
            ),
            observed_value=value,
            threshold={
                "warning": thresholds["warning"],
                "critical": thresholds["critical"],
                "unit": thresholds.get("unit"),
            },
            evidence=[evidence],
            limitations=[
                "This finding describes the eligible measurement, "
                "not a confirmed hardware fault."
            ],
            source=source,
        )

    return status, finding, evidence


def _cpu_temperature_sensors(
    sensors: Any,
) -> list[Mapping[str, Any]]:
    if not isinstance(sensors, list):
        return []

    matches = []
    for sensor in sensors:
        if not isinstance(sensor, Mapping):
            continue

        if str(sensor.get("hardware_type", "")).casefold() != "cpu":
            continue
        if str(sensor.get("sensor_type", "")).casefold() != "temperature":
            continue
        if sensor.get("usable") is not True:
            continue
        if sensor.get("eligible_for_current_assessment") is not True:
            continue

        value = sensor.get("value")
        if _number(value):
            matches.append(sensor)

    return matches


def _evaluate_cpu(
    snapshot: Mapping[str, Any],
    rules: Mapping[str, Any],
) -> dict[str, Any]:
    measurements = snapshot.get("measurements", {})
    if not isinstance(measurements, Mapping):
        measurements = {}

    findings = []
    evidence = []
    statuses = []
    limitations = []

    status, finding, item = _evaluate_threshold_metric(
        subsystem="cpu",
        metric_name="CPU utilization",
        metric=measurements.get("cpu_usage_percent"),
        rule_id=RULE_IDS["CPU_USAGE_HIGH"],
        title="CPU utilization elevated",
        thresholds=rules["cpu_usage_percent"],
        source="normalized_monitoring_snapshot",
    )
    statuses.append(status)
    if finding:
        findings.append(finding)
    if item:
        evidence.append(item)
    else:
        limitations.append(
            "Current CPU utilization is unavailable or not eligible."
        )

    cpu_sensors = _cpu_temperature_sensors(snapshot.get("sensors"))
    if cpu_sensors:
        sensor_statuses = []
        for sensor in cpu_sensors:
            value = float(sensor["value"])
            sensor_status = _status_from_value(
                value, rules["cpu_temperature_c"]
            )
            sensor_statuses.append(sensor_status)

            item = {
                "metric": "CPU temperature",
                "value": value,
                "unit": sensor.get("unit"),
                "sensor_name": sensor.get("sensor_name"),
                "hardware_name": sensor.get("hardware_name"),
                "collected_at": sensor.get("collected_at"),
                "source": sensor.get("source"),
            }
            evidence.append(item)

            if sensor_status in (WARNING, CRITICAL):
                findings.append(_finding(
                    rule_id=RULE_IDS["CPU_TEMPERATURE_HIGH"],
                    subsystem="cpu",
                    severity=sensor_status,
                    title="CPU temperature elevated",
                    message=(
                        f"Validated CPU temperature measured {value:g}°C."
                    ),
                    observed_value=value,
                    threshold=dict(rules["cpu_temperature_c"]),
                    evidence=[item],
                    limitations=[
                        "Application policy thresholds are not "
                        "manufacturer-certified limits."
                    ],
                    source="validated_cpu_temperature_sensor",
                ))

        statuses.append(_worst_status(sensor_statuses))
    else:
        statuses.append(INSUFFICIENT_DATA)
        limitations.append(
            "No fresh, eligible, validated CPU temperature sensor "
            "was available. Motherboard temperature is not substituted."
        )

    final_status = _worst_status(statuses)
    coverage = (
        "complete"
        if all(item != INSUFFICIENT_DATA for item in statuses)
        else "partial"
    )

    return _subsystem(
        final_status, findings, evidence, limitations, coverage
    )


def _evaluate_memory(
    snapshot: Mapping[str, Any],
    rules: Mapping[str, Any],
) -> dict[str, Any]:
    measurements = snapshot.get("measurements", {})
    if not isinstance(measurements, Mapping):
        measurements = {}

    status, finding, evidence = _evaluate_threshold_metric(
        subsystem="memory",
        metric_name="Memory utilization",
        metric=measurements.get("memory_usage_percent"),
        rule_id=RULE_IDS["MEMORY_USAGE_HIGH"],
        title="Memory utilization elevated",
        thresholds=rules["memory_usage_percent"],
        source="normalized_monitoring_snapshot",
    )

    findings = [finding] if finding else []
    evidence_list = [evidence] if evidence else []
    limitations = [] if evidence else [
        "Current memory utilization is unavailable or not eligible."
    ]

    return _subsystem(
        status,
        findings,
        evidence_list,
        limitations,
        "complete" if evidence else "none",
    )


def _evaluate_gpu(
    snapshot: Mapping[str, Any],
    rules: Mapping[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    gpus = snapshot.get("gpus")
    if not isinstance(gpus, list) or not gpus:
        return (
            _subsystem(
                INSUFFICIENT_DATA,
                limitations=["No GPU records were available."],
                coverage="none",
            ),
            [],
        )

    findings = []
    evidence = []
    device_statuses = []
    thermal_records = []
    limitations = []

    for index, gpu in enumerate(gpus):
        if not isinstance(gpu, Mapping):
            device_statuses.append(INSUFFICIENT_DATA)
            limitations.append(f"GPU record {index} is invalid.")
            continue

        temperature = gpu.get("temperature_c")
        value = _metric_value(temperature)

        if value is None:
            device_statuses.append(INSUFFICIENT_DATA)
            limitations.append(
                f"GPU {gpu.get('name') or index} has no fresh, "
                "eligible temperature measurement."
            )
            continue

        status = _status_from_value(
            value, rules["gpu_temperature_c"]
        )
        device_statuses.append(status)

        item = {
            "gpu_index": gpu.get("index", index),
            "gpu_name": gpu.get("name"),
            "metric": "GPU temperature",
            "value": value,
            "unit": rules["gpu_temperature_c"].get("unit"),
            "collected_at": temperature.get("collected_at"),
            "source": temperature.get("source"),
        }
        evidence.append(item)
        thermal_records.append({
            "subsystem": "gpu",
            "status": status,
            "evidence": item,
        })

        if status in (WARNING, CRITICAL):
            findings.append(_finding(
                rule_id=RULE_IDS["GPU_TEMPERATURE_HIGH"],
                subsystem="gpu",
                severity=status,
                title="GPU temperature elevated",
                message=(
                    f"{gpu.get('name') or 'GPU'} temperature measured "
                    f"{value:g}°C."
                ),
                observed_value=value,
                threshold=dict(rules["gpu_temperature_c"]),
                evidence=[item],
                limitations=[
                    "Application policy thresholds are not "
                    "manufacturer-certified limits."
                ],
                source="normalized_gpu_temperature",
            ))

    final_status = _worst_status(device_statuses)
    coverage = (
        "complete"
        if all(s != INSUFFICIENT_DATA for s in device_statuses)
        else "partial"
    )

    return (
        _subsystem(
            final_status,
            findings,
            evidence,
            limitations,
            coverage,
        ),
        thermal_records,
    )


def _evaluate_thermal(
    snapshot: Mapping[str, Any],
    cpu_result: Mapping[str, Any],
    gpu_thermal: list[dict[str, Any]],
    rules: Mapping[str, Any],
) -> dict[str, Any]:
    records = []

    for item in cpu_result.get("evidence", []):
        if item.get("metric") == "CPU temperature":
            value = item.get("value")
            if _number(value):
                records.append({
                    "subsystem": "cpu",
                    "status": _status_from_value(
                        float(value), rules["cpu_temperature_c"]
                    ),
                    "evidence": item,
                })

    records.extend(gpu_thermal)

    expected_gpu_count = len(snapshot.get("gpus", [])) if isinstance(
        snapshot.get("gpus"), list
    ) else 0

    cpu_covered = any(
        item["subsystem"] == "cpu" for item in records
    )
    gpu_covered = sum(
        1 for item in records if item["subsystem"] == "gpu"
    )

    if not records:
        return _subsystem(
            INSUFFICIENT_DATA,
            limitations=["No eligible CPU or GPU temperature readings."],
            coverage="none",
        )

    status = _worst_status([item["status"] for item in records])
    complete = cpu_covered and gpu_covered == expected_gpu_count

    limitations = []
    if not cpu_covered:
        limitations.append("CPU temperature coverage is unavailable.")
    if gpu_covered < expected_gpu_count:
        limitations.append(
            "One or more GPU temperature readings are unavailable."
        )

    if status == HEALTHY and not complete:
        status = INSUFFICIENT_DATA

    return _subsystem(
        status,
        findings=[],
        evidence=records,
        limitations=limitations,
        coverage="complete" if complete else "partial",
    )


def _evaluate_storage(snapshot: Mapping[str, Any]) -> dict[str, Any]:
    storage = snapshot.get("storage")
    if not isinstance(storage, Mapping):
        return _subsystem(
            INSUFFICIENT_DATA,
            limitations=["Storage assessment data is unavailable."],
            coverage="none",
        )

    drives = storage.get("drives")
    if not isinstance(drives, list) or not drives:
        return _subsystem(
            INSUFFICIENT_DATA,
            limitations=["No storage drive records were available."],
            coverage="none",
        )

    findings = []
    evidence = []
    statuses = []
    limitations = []

    for drive in drives:
        if not isinstance(drive, Mapping):
            statuses.append(INSUFFICIENT_DATA)
            limitations.append("An invalid drive record was encountered.")
            continue

        device = drive.get("device") or drive.get("model") or "Unknown drive"
        collection = drive.get("collection_status")
        analysis = drive.get("health_status")
        drive_findings = drive.get("findings", [])

        if not isinstance(drive_findings, list):
            drive_findings = []

        drive_statuses = []

        for original in drive_findings:
            if not isinstance(original, Mapping):
                continue

            severity = str(original.get("severity", "")).upper()
            if severity not in ("INFO", "WARNING", "CRITICAL"):
                continue

            if severity == "CRITICAL":
                drive_statuses.append(CRITICAL)
            elif severity == "WARNING":
                drive_statuses.append(WARNING)

            findings.append(_finding(
                rule_id=RULE_IDS["STORAGE_EXISTING_FINDING"],
                subsystem="storage",
                severity=severity,
                title=f"Storage finding: {original.get('code', 'unknown')}",
                message=str(original.get("message", "")),
                observed_value=None,
                threshold=None,
                evidence=[{
                    "device": device,
                    "original_code": original.get("code"),
                    "original_severity": severity,
                    "collection_status": collection,
                }],
                recommendations=[
                    original["recommendation"]
                ] if original.get("recommendation") else [],
                limitations=[
                    "Severity and interpretation are inherited "
                    "from StorageAnalyzer."
                ],
                source="StorageAnalyzer",
            ))

        if analysis == "CRITICAL":
            drive_statuses.append(CRITICAL)
        elif analysis == "WARNING":
            drive_statuses.append(WARNING)

        complete = collection == "COMPLETE"
        smart_passed = drive.get("smart_passed") is True

        if not complete:
            drive_statuses.append(INSUFFICIENT_DATA)
            limitations.append(
                f"{device}: SMART collection is {collection or 'unknown'}."
            )
        elif analysis == "UNKNOWN" or not smart_passed:
            drive_statuses.append(INSUFFICIENT_DATA)
            limitations.append(
                f"{device}: no complete positive SMART health result "
                "was established."
            )
        elif not drive_statuses:
            drive_statuses.append(HEALTHY)

        statuses.append(_worst_status(drive_statuses))
        evidence.append({
            "device": device,
            "collection_status": collection,
            "health_status": analysis,
            "smart_passed": drive.get("smart_passed"),
            "finding_count": len(drive_findings),
        })

    return _subsystem(
        _worst_status(statuses),
        findings,
        evidence,
        limitations,
        "complete" if all(
            item == HEALTHY or item in (WARNING, CRITICAL)
            for item in statuses
        ) else "partial",
    )


def _evaluate_reliability(
    crash_report: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if crash_report is None:
        return _subsystem(
            NOT_EVALUATED,
            limitations=["No Crash Analyzer report was supplied."],
            coverage="not_evaluated",
        )

    if not isinstance(crash_report, Mapping):
        raise TypeError("crash_report must be a mapping or None")

    incidents = crash_report.get("incidents")
    if not isinstance(incidents, list):
        return _subsystem(
            INSUFFICIENT_DATA,
            limitations=["Crash Analyzer report has no valid incidents list."],
            coverage="none",
        )

    findings = []
    evidence = []
    raw_limitations = crash_report.get("limitations", [])

    if isinstance(raw_limitations, list):
        limitations = list(raw_limitations)
    else:
        limitations = [
            "Crash Analyzer limitations were malformed."
        ]

    for incident in incidents:
        if not isinstance(incident, Mapping):
            continue

        assessment = incident.get("assessment", {})
        if not isinstance(assessment, Mapping):
            assessment = {}

        evidence_assessment = assessment.get("evidence", {})
        if not isinstance(evidence_assessment, Mapping):
            evidence_assessment = {}

        incident_type = incident.get("incident_type")
        incident_id = incident.get("incident_id")

        item = {
            "incident_id": incident_id,
            "incident_type": incident_type,
            "title": incident.get("title"),
            "classification_confidence": incident.get(
                "classification_confidence"
            ),
            "evidence_coverage": evidence_assessment.get("coverage"),
            "windows_event_count": evidence_assessment.get(
                "windows_event_count"
            ),
            "monitoring_session_count": evidence_assessment.get(
                "monitoring_session_count"
            ),
            "metric_sample_count": evidence_assessment.get(
                "metric_sample_count"
            ),
            "root_cause_assessment": incident.get(
                "root_cause_assessment"
            ),
            "root_cause_confidence": incident.get(
                "root_cause_confidence"
            ),
        }
        evidence.append(item)

        findings.append(_finding(
            rule_id="RELIABILITY_INCIDENT_RECORDED",
            subsystem="reliability",
            severity="WARNING",
            title=str(incident.get("title") or "Reliability incident recorded"),
            message=(
                f"Crash Analyzer recorded {incident_type or 'an incident'} "
                f"({incident_id or 'unknown ID'})."
            ),
            observed_value=incident_type,
            threshold=None,
            evidence=[item],
            recommendations=[
                "Review the incident diagnostic report and its evidence gaps."
            ],
            limitations=[
                "Incident classification does not establish root cause.",
                "This finding does not prove a hardware fault.",
            ],
            source="Crash Analyzer",
        ))

    if findings:
        status = WARNING
    elif crash_report.get("recognized_event_count") == 0:
        status = HEALTHY
        limitations.append(
            "No recognized incidents were present in the analyzed records; "
            "this does not prove that no reliability issues occurred."
        )
    else:
        status = INSUFFICIENT_DATA

    return _subsystem(
        status,
        findings,
        evidence,
        limitations,
        "complete" if status == HEALTHY else (
            "partial" if findings else "unknown"
        ),
    )


def evaluate_health(
    snapshot: Mapping[str, Any],
    *,
    history: Mapping[str, Any] | None = None,
    crash_report: Mapping[str, Any] | None = None,
    thresholds: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate normalized live telemetry and optional supporting evidence.

    This function does not access databases, collect telemetry, mutate inputs,
    infer root causes, or calculate the Phase 14.3 overall status.
    """

    if not isinstance(snapshot, Mapping):
        raise TypeError("snapshot must be a mapping")

    rules = _thresholds(thresholds)

    cpu = _evaluate_cpu(snapshot, rules)
    gpu, gpu_thermal = _evaluate_gpu(snapshot, rules)
    memory = _evaluate_memory(snapshot, rules)
    thermal = _evaluate_thermal(snapshot, cpu, gpu_thermal, rules)
    storage = _evaluate_storage(snapshot)
    reliability = _evaluate_reliability(crash_report)

    historical = {}
    if history is None:
        historical["status"] = NOT_EVALUATED
        historical["limitations"] = [
            "No historical evidence was supplied."
        ]
    elif not isinstance(history, Mapping):
        raise TypeError("history must be a mapping or None")
    else:
        for metric_name, result in history.items():
            if not isinstance(result, Mapping):
                historical[metric_name] = {
                    "status": INSUFFICIENT_DATA,
                    "limitations": ["Invalid history result."],
                }
                continue

            sessions = result.get("sessions", [])
            session_results = []
            if isinstance(sessions, list):
                for session in sessions:
                    if not isinstance(session, Mapping):
                        continue
                    gate = session.get("gate", {})
                    if not isinstance(gate, Mapping):
                        gate = {}
                    session_results.append({
                        "session_id": session.get("session_id"),
                        "gate": dict(gate),
                        "observation_count": len(
                            session.get("observations", [])
                        ) if isinstance(
                            session.get("observations"), list
                        ) else 0,
                        "coverage": session.get("coverage"),
                    })

            historical[metric_name] = {
                "status": (
                    "sufficient_history"
                    if session_results and any(
                        item["gate"].get("eligible") is True
                        for item in session_results
                    )
                    else "insufficient_history"
                ),
                "sessions": session_results,
                "limitations": list(result.get("limitations", []))
                if isinstance(result.get("limitations", []), list)
                else [],
            }

    return {
        "schema_version": 1,
        "evaluator": "PC Health Monitor Deterministic Health Evaluator",
        "evaluator_version": EVALUATOR_VERSION,
        "policy_version": POLICY_VERSION,
        "evaluated_at_utc": datetime.now(timezone.utc).isoformat(),
        "source_timestamp": snapshot.get("timestamp"),
        "read_only": True,
        "subsystems": {
            "cpu": cpu,
            "gpu": gpu,
            "memory": memory,
            "thermal": thermal,
            "storage": storage,
            "reliability": reliability,
        },
        "historical_evidence": historical,
        "provider_coverage": _provider_evidence(snapshot),
        "policy": {
            "thresholds": rules,
            "thresholds_are_configurable_application_defaults": True,
            "not_manufacturer_certified": True,
        },
        "limitations": [
            "A single observation is not evidence of sustained pressure.",
            "Missing or stale telemetry is not interpreted as healthy.",
            "Findings do not establish root cause.",
        ],
    }
