
"""Centralized policy definitions for PC health evaluation.

These are configurable application policy defaults, not manufacturer-certified
hardware limits. Evaluation logic must preserve missing and insufficient data.
"""

from types import MappingProxyType


POLICY_VERSION = "1.0"


# Status values shared by the health evaluation layer.
HEALTHY = "healthy"
WARNING = "warning"
CRITICAL = "critical"
INSUFFICIENT_DATA = "insufficient_data"
NOT_EVALUATED = "not_evaluated"


# Configurable numerical thresholds.
# Values represent percentage or degrees Celsius as indicated.
DEFAULT_THRESHOLDS = MappingProxyType({
    "cpu_usage_percent": MappingProxyType({
        "warning": 90.0,
        "critical": 98.0,
        "unit": "%",
    }),
    "memory_usage_percent": MappingProxyType({
        "warning": 90.0,
        "critical": 97.0,
        "unit": "%",
    }),
    "cpu_temperature_c": MappingProxyType({
        "warning": 85.0,
        "critical": 95.0,
        "unit": "°C",
    }),
    "gpu_temperature_c": MappingProxyType({
        "warning": 85.0,
        "critical": 95.0,
        "unit": "°C",
    }),
})


# Historical evidence requirements.
HISTORICAL_GATES = MappingProxyType({
    "short_term": MappingProxyType({
        "minimum_samples": 10,
        "minimum_span_seconds": 300,
    }),
    "hourly": MappingProxyType({
        "minimum_buckets": 6,
        "minimum_span_seconds": 21600,
    }),
})


# Stable rule identifiers.
RULE_IDS = MappingProxyType({
    "CPU_USAGE_HIGH": "CPU_USAGE_HIGH",
    "CPU_TEMPERATURE_HIGH": "CPU_TEMPERATURE_HIGH",
    "MEMORY_USAGE_HIGH": "MEMORY_USAGE_HIGH",
    "GPU_TEMPERATURE_HIGH": "GPU_TEMPERATURE_HIGH",
    "STORAGE_EXISTING_FINDING": "STORAGE_EXISTING_FINDING",
    "SENSOR_COVERAGE_LIMITED": "SENSOR_COVERAGE_LIMITED",
    "PROVIDER_UNAVAILABLE": "PROVIDER_UNAVAILABLE",
})


# Subsystems required for the initial overall health rollup.
REQUIRED_SUBSYSTEMS = (
    "cpu",
    "gpu",
    "memory",
    "thermal",
    "storage",
    "reliability",
)
