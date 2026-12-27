"""Read-only historical evidence retrieval for PC health evaluation.

History is assessed independently per metric and monitoring session.
This module does not calculate health status or infer causation.
"""

import math

from core.health_rules import HISTORICAL_GATES
from core.storage_engine import connect, iso


MAX_LIMIT = 10000


def _validate_limit(limit):
    if type(limit) is not int or not 1 <= limit <= MAX_LIMIT:
        raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")


def _validate_window(start, end):
    for name, value in (("start", start), ("end", end)):
        if value is not None:
            if type(value) not in (int, float) or not math.isfinite(value):
                raise ValueError(f"{name} must be a finite Unix timestamp")

    if start is not None and end is not None and start >= end:
        raise ValueError("start must be earlier than end")


def _valid_number(value):
    return (
        type(value) in (int, float)
        and math.isfinite(value)
    )


def _gate_result(count, span, minimum_count, minimum_span):
    eligible = count >= minimum_count and span >= minimum_span

    return {
        "eligible": eligible,
        "status": (
            "sufficient_history"
            if eligible
            else "insufficient_history"
        ),
        "observed_count": count,
        "required_count": minimum_count,
        "observed_span_seconds": round(span, 3),
        "required_span_seconds": minimum_span,
    }


def _window_clause(column, start, end):
    clauses = []
    parameters = []

    if start is not None:
        clauses.append(f"{column} >= ?")
        parameters.append(float(start))

    if end is not None:
        clauses.append(f"{column} <= ?")
        parameters.append(float(end))

    if not clauses:
        return "", ()

    return " AND " + " AND ".join(clauses), tuple(parameters)


def _group_by_session(records):
    grouped = {}

    for record in records:
        grouped.setdefault(record["session_id"], []).append(record)

    return grouped


def read_short_term_history(
    path,
    metric_name,
    start=None,
    end=None,
    limit=MAX_LIMIT,
):
    """Read numeric metric observations, grouped by monitoring session.

    Each session is evaluated independently against the short-term gate.
    The metrics-to-samples join preserves the provider status recorded when
    the metric was persisted.
    """
    if not isinstance(metric_name, str) or not metric_name.strip():
        raise ValueError("metric_name must be a non-empty string")

    _validate_limit(limit)
    _validate_window(start, end)

    gate = HISTORICAL_GATES["short_term"]
    minimum_samples = gate["minimum_samples"]
    minimum_span = gate["minimum_span_seconds"]

    window_sql, window_parameters = _window_clause(
        "m.collected_at", start, end
    )

    conn = connect(path, readonly=True)

    try:
        conn.execute("BEGIN")

        rows = conn.execute(
            """
            SELECT
                m.session_id,
                m.sequence,
                m.provider,
                m.name,
                m.collected_at,
                m.value,
                m.unit,
                s.status,
                s.collected_at
            FROM metrics AS m
            JOIN samples AS s
              ON s.session_id = m.session_id
             AND s.sequence = m.sequence
             AND s.provider = m.provider
            WHERE m.name = ?
            """
            + window_sql
            + """
            ORDER BY m.collected_at DESC, m.session_id, m.sequence
            LIMIT ?
            """,
            (metric_name, *window_parameters, limit),
        ).fetchall()

        records = []

        for (
            session_id,
            sequence,
            provider,
            name,
            collected_at,
            value,
            unit,
            provider_status,
            sample_collected_at,
        ) in reversed(rows):

            # Reject malformed or inconsistent persisted observations.
            if not _valid_number(collected_at):
                continue

            if not _valid_number(value):
                continue

            if not _valid_number(sample_collected_at):
                continue

            if collected_at != sample_collected_at:
                continue

            records.append({
                "session_id": session_id,
                "sequence": sequence,
                "provider": provider,
                "provider_status": provider_status,
                "metric_name": name,
                "timestamp": iso(collected_at),
                "timestamp_epoch": float(collected_at),
                "value": float(value),
                "unit": unit,
            })

        sessions = []

        for session_id, observations in _group_by_session(records).items():
            timestamps = sorted({
                item["timestamp_epoch"]
                for item in observations
            })

            span = (
                timestamps[-1] - timestamps[0]
                if len(timestamps) >= 2
                else 0.0
            )

            gate_result = _gate_result(
                len(timestamps),
                span,
                minimum_samples,
                minimum_span,
            )

            sessions.append({
                "session_id": session_id,
                "metric_name": metric_name,
                "unit": observations[0]["unit"],
                "observation_count": len(observations),
                "first_observed": observations[0]["timestamp"],
                "last_observed": observations[-1]["timestamp"],
                "coverage_seconds": round(span, 3),
                **gate_result,
                "observations": observations,
                "limitations": (
                    []
                    if gate_result["eligible"]
                    else [
                        "This session does not meet the configured "
                        "short-term history requirements."
                    ]
                ),
            })

        return {
            "scope": "short-term metric history",
            "metric_name": metric_name,
            "gate": dict(gate),
            "sessions_examined": len(sessions),
            "sessions": sessions,
            "limitations": [
                "Eligibility is assessed independently per session.",
                "Provider status is preserved as recorded during collection.",
                "History eligibility does not establish hardware health.",
            ],
        }

    finally:
        conn.close()


def read_hourly_history(
    path,
    metric_name,
    start=None,
    end=None,
    limit=MAX_LIMIT,
):
    """Read hourly aggregates, grouped by monitoring session.

    The hourly gate requires both the configured number of distinct buckets
    and the configured timestamp span. Buckets from separate sessions are
    never combined to satisfy the gate.
    """
    if not isinstance(metric_name, str) or not metric_name.strip():
        raise ValueError("metric_name must be a non-empty string")

    _validate_limit(limit)
    _validate_window(start, end)

    gate = HISTORICAL_GATES["hourly"]
    minimum_buckets = gate["minimum_buckets"]
    minimum_span = gate["minimum_span_seconds"]

    window_sql, window_parameters = _window_clause(
        "h.hour_start", start, end
    )

    conn = connect(path, readonly=True)

    try:
        conn.execute("BEGIN")

        rows = conn.execute(
            """
            SELECT
                h.session_id,
                h.hour_start,
                h.name,
                h.unit,
                h.count,
                h.total,
                h.minimum,
                h.maximum
            FROM hourly AS h
            WHERE h.name = ?
            """
            + window_sql
            + """
            ORDER BY h.hour_start DESC, h.session_id
            LIMIT ?
            """,
            (metric_name, *window_parameters, limit),
        ).fetchall()

        records = []

        for (
            session_id,
            hour_start,
            name,
            unit,
            count,
            total,
            minimum,
            maximum,
        ) in reversed(rows):

            if type(hour_start) is not int:
                continue

            if type(count) is not int or count <= 0:
                continue

            if not all(
                _valid_number(value)
                for value in (total, minimum, maximum)
            ):
                continue

            if minimum > maximum:
                continue

            records.append({
                "session_id": session_id,
                "hour_start": hour_start,
                "timestamp": iso(hour_start),
                "metric_name": name,
                "unit": unit,
                "count": count,
                "total": float(total),
                "average": float(total) / count,
                "minimum": float(minimum),
                "maximum": float(maximum),
            })

        sessions = []

        for session_id, buckets in _group_by_session(records).items():
            timestamps = sorted({
                bucket["hour_start"]
                for bucket in buckets
            })

            span = (
                timestamps[-1] - timestamps[0]
                if len(timestamps) >= 2
                else 0.0
            )

            gate_result = _gate_result(
                len(timestamps),
                span,
                minimum_buckets,
                minimum_span,
            )

            sessions.append({
                "session_id": session_id,
                "metric_name": metric_name,
                "unit": buckets[0]["unit"],
                "bucket_count": len(timestamps),
                "first_bucket": buckets[0]["timestamp"],
                "last_bucket": buckets[-1]["timestamp"],
                "coverage_seconds": round(span, 3),
                **gate_result,
                "buckets": buckets,
                "limitations": (
                    []
                    if gate_result["eligible"]
                    else [
                        "This session does not meet the configured "
                        "hourly history requirements."
                    ]
                ),
            })

        return {
            "scope": "hourly metric history",
            "metric_name": metric_name,
            "gate": dict(gate),
            "sessions_examined": len(sessions),
            "sessions": sessions,
            "limitations": [
                "Eligibility is assessed independently per session.",
                "Hourly bucket count is not the number of raw observations.",
                "History eligibility does not establish hardware health.",
            ],
        }

    finally:
        conn.close()
