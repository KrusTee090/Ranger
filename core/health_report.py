"""Read-only health report aggregation and overall status rollup."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from typing import Any, Mapping

from core.health_rules import (
    POLICY_VERSION,
    REQUIRED_SUBSYSTEMS,
    HEALTHY,
    WARNING,
    CRITICAL,
    INSUFFICIENT_DATA,
    NOT_EVALUATED,
)


REPORT_VERSION = "1.0"
REPORT_SCHEMA_VERSION = 1

_VALID_STATUSES = {
    HEALTHY,
    WARNING,
    CRITICAL,
    INSUFFICIENT_DATA,
    NOT_EVALUATED,
}


def _overall_status(statuses: list[str]) -> str:
    """Roll up required subsystem statuses using explicit precedence."""
    if not statuses:
        return NOT_EVALUATED

    if CRITICAL in statuses:
        return CRITICAL

    if WARNING in statuses:
        return WARNING

    if all(status == NOT_EVALUATED for status in statuses):
        return NOT_EVALUATED

    if any(
        status in (INSUFFICIENT_DATA, NOT_EVALUATED)
        for status in statuses
    ):
        return INSUFFICIENT_DATA

    if all(status == HEALTHY for status in statuses):
        return HEALTHY

    return INSUFFICIENT_DATA


def _normalise_subsystem(
    name: str,
    value: Any,
) -> tuple[dict[str, Any], list[str]]:
    """Return a safe, detached subsystem representation."""
    extra_limitations = []

    if not isinstance(value, Mapping):
        return {
            "status": INSUFFICIENT_DATA,
            "coverage": "none",
            "findings": [],
            "evidence": [],
            "limitations": [
                "Subsystem assessment is missing or malformed."
            ],
        }, [f"{name}: subsystem assessment is unavailable."]

    status = value.get("status")
    if status not in _VALID_STATUSES:
        status = INSUFFICIENT_DATA
        extra_limitations.append(
            f"{name}: invalid or missing subsystem status."
        )

    findings = value.get("findings", [])
    if not isinstance(findings, list):
        findings = []
        extra_limitations.append(
            f"{name}: findings data was malformed."
        )

    evidence = value.get("evidence", [])
    if not isinstance(evidence, list):
        evidence = []
        extra_limitations.append(
            f"{name}: evidence data was malformed."
        )

    limitations = value.get("limitations", [])
    if not isinstance(limitations, list):
        limitations = [
            "Subsystem limitations data was malformed."
        ]

    clean_findings = []
    for finding in findings:
        if not isinstance(finding, Mapping):
            extra_limitations.append(
                f"{name}: an invalid finding was omitted."
            )
            continue

        item = deepcopy(dict(finding))
        severity = str(item.get("severity", "")).upper()

        # INFO is retained as a finding severity, but its status uses
        # the approved subsystem status vocabulary.
        if severity == "INFO":
            item["status"] = HEALTHY
        elif severity in ("WARNING", "CRITICAL"):
            item["status"] = severity.lower()
        clean_findings.append(item)

    clean_evidence = [
        deepcopy(item)
        for item in evidence
        if isinstance(item, Mapping)
    ]

    if len(clean_evidence) != len(evidence):
        extra_limitations.append(
            f"{name}: invalid evidence entries were omitted."
        )

    return {
        "status": status,
        "coverage": value.get("coverage", "unknown"),
        "findings": clean_findings,
        "evidence": clean_evidence,
        "limitations": deepcopy(limitations),
    }, extra_limitations


def build_health_report(
    evaluation: Mapping[str, Any],
) -> dict[str, Any]:
    """Build a detached report from a subsystem evaluation.

    Does not access databases, collect telemetry, mutate the input,
    or infer root causes.
    """
    if not isinstance(evaluation, Mapping):
        raise TypeError("evaluation must be a mapping")

    source_subsystems = evaluation.get("subsystems", {})
    if not isinstance(source_subsystems, Mapping):
        source_subsystems = {}

    subsystems = {}
    statuses = []
    findings = []
    evidence = []
    limitations = []

    for name in REQUIRED_SUBSYSTEMS:
        result, extra = _normalise_subsystem(
            name,
            source_subsystems.get(name),
        )
        subsystems[name] = result
        statuses.append(result["status"])
        limitations.extend(extra)

        for finding in result["findings"]:
            item = deepcopy(finding)
            item.setdefault("subsystem", name)
            findings.append(item)

        for evidence_item in result["evidence"]:
            item = deepcopy(evidence_item)
            item.setdefault("subsystem", name)
            evidence.append(item)

        for limitation in result["limitations"]:
            if isinstance(limitation, str):
                limitations.append(f"{name}: {limitation}")

    overall = _overall_status(statuses)

    status_counts = {
        status: statuses.count(status)
        for status in (
            HEALTHY,
            WARNING,
            CRITICAL,
            INSUFFICIENT_DATA,
            NOT_EVALUATED,
        )
    }

    coverage_counts = {}
    for result in subsystems.values():
        coverage = result["coverage"]
        coverage_counts[coverage] = (
            coverage_counts.get(coverage, 0) + 1
        )

    evaluation_limitations = evaluation.get("limitations", [])
    if isinstance(evaluation_limitations, list):
        limitations.extend(
            item for item in evaluation_limitations
            if isinstance(item, str)
        )
    else:
        limitations.append(
            "Evaluator-level limitations data was malformed."
        )

    provider_coverage = evaluation.get("provider_coverage", [])
    if not isinstance(provider_coverage, list):
        provider_coverage = []
        limitations.append(
            "Provider coverage data was malformed."
        )

    historical_evidence = evaluation.get(
        "historical_evidence", {}
    )
    if not isinstance(historical_evidence, Mapping):
        historical_evidence = {}
        limitations.append(
            "Historical evidence data was malformed."
        )

    policy = evaluation.get("policy", {})
    if not isinstance(policy, Mapping):
        policy = {}
        limitations.append("Policy metadata was malformed.")

    return {
        "schema_version": REPORT_SCHEMA_VERSION,
        "report_type": "health_assessment",
        "report_version": REPORT_VERSION,
        "generated_at_utc": datetime.now(
            timezone.utc
        ).isoformat(),
        "read_only": True,
        "overall_status": overall,
        "summary": {
            "required_subsystem_count": len(REQUIRED_SUBSYSTEMS),
            "status_counts": status_counts,
            "finding_count": len(findings),
            "evidence_count": len(evidence),
        },
        "subsystems": subsystems,
        "findings": findings,
        "evidence": evidence,
        "coverage": {
            "subsystem_counts": coverage_counts,
            "required_subsystems": list(REQUIRED_SUBSYSTEMS),
        },
        "provider_coverage": deepcopy(provider_coverage),
        "historical_evidence": deepcopy(dict(historical_evidence)),
        "policy": deepcopy(dict(policy)),
        "metadata": {
            "evaluator": evaluation.get("evaluator"),
            "evaluator_version": evaluation.get(
                "evaluator_version"
            ),
            "policy_version": evaluation.get(
                "policy_version",
                POLICY_VERSION,
            ),
            "source_timestamp": evaluation.get(
                "source_timestamp"
            ),
        },
        "limitations": limitations,
    }
