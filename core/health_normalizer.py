
"""Normalize MonitoringEngine snapshots for health evaluation.

This module does not assess hardware health, infer root causes, or modify
monitoring data. Missing and unusable readings remain explicitly unavailable.

Storage findings are preserved from StorageAnalyzer without recalculating
SMART thresholds or changing their severity.
"""

import math
from collections.abc import Mapping


NORMALIZER_VERSION = "1.0"

VALID_PROVIDER_STATUSES = {
    "OK",
    "DEGRADED",
    "UNAVAILABLE",
    "ERROR",
    "NOT_COLLECTED",
}

USABLE_SENSOR_STATUSES = {"VALID"}


def _is_number(value):
    """Return True only for finite numeric values, excluding booleans."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _number(value):
    """Return a finite number or None."""
    return value if _is_number(value) else None


def _nonnegative_int(value):
    """Return a non-negative integer, excluding booleans."""
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= 0
    ):
        return value

    return None


def _mapping(value):
    """Return a mapping or an empty mapping."""
    return value if isinstance(value, Mapping) else {}


def _sequence(value):
    """Return a list or an empty list."""
    return value if isinstance(value, list) else []


def _detached(value):
    """Create a detached, JSON-compatible copy of input data."""
    if isinstance(value, Mapping):
        return {
            str(key): _detached(item)
            for key, item in value.items()
        }

    if isinstance(value, list):
        return [_detached(item) for item in value]

    if isinstance(value, tuple):
        return [_detached(item) for item in value]

    if isinstance(value, float) and not math.isfinite(value):
        return None

    if value is None or isinstance(value, (str, int, float, bool)):
        return value

    return str(value)


def _normalize_provider(name, provider):
    provider = _mapping(provider)

    status = provider.get("status", "NOT_COLLECTED")

    if status not in VALID_PROVIDER_STATUSES:
        status = "UNKNOWN"

    stale = provider.get("stale") is True
    fresh = provider.get("fresh") is True

    return {
        "name": name,
        "status": status,
        "fresh": fresh,
        "stale": stale,
        "attempted": provider.get("attempted") is True,
        "age_seconds": _number(provider.get("age_seconds")),
        "interval_seconds": _number(
            provider.get("interval_seconds")
        ),
        "collected_at": provider.get("collected_at"),
        "last_attempt_at": provider.get("last_attempt_at"),
        "duration_seconds": _number(
            provider.get("duration_seconds")
        ),
        "attempts": _nonnegative_int(provider.get("attempts")),
        "successful_samples": _nonnegative_int(
            provider.get("successful_samples")
        ),
        "error": _detached(provider.get("error")),
        "data_available": isinstance(
            provider.get("data"), (dict, list)
        ),
        "eligible_for_current_assessment": (
            fresh
            and not stale
            and status in {"OK", "DEGRADED"}
        ),
    }


def _normalize_metric(value, unit, provider_name, provider):
    provider = _mapping(provider)
    value = _number(value)

    return {
        "value": value,
        "unit": unit,
        "source": provider_name if value is not None else None,
        "collected_at": (
            provider.get("collected_at")
            if value is not None
            else None
        ),
        "available": value is not None,
        "eligible_for_current_assessment": (
            value is not None
            and provider.get("fresh") is True
            and provider.get("stale") is not True
            and provider.get("status") in {"OK", "DEGRADED"}
        ),
    }


def _normalize_sensor(sensor, provider):
    sensor = _mapping(sensor)
    provider = _mapping(provider)

    raw_value = _number(sensor.get("raw_value"))
    value = _number(sensor.get("value"))

    status = sensor.get("status", "UNKNOWN")

    usable = (
        sensor.get("usable") is True
        and status in USABLE_SENSOR_STATUSES
        and value is not None
    )

    fresh = (
        provider.get("fresh") is True
        and provider.get("stale") is not True
        and provider.get("status") in {"OK", "DEGRADED"}
    )

    return {
        "hardware_name": sensor.get("hardware_name"),
        "hardware_type": sensor.get("hardware_type"),
        "hardware_id": sensor.get("hardware_id"),
        "sensor_name": sensor.get("sensor_name"),
        "sensor_id": sensor.get("sensor_id"),
        "sensor_type": sensor.get("sensor_type"),
        "unit": sensor.get("unit"),

        "source": sensor.get("source"),
        "fallback": sensor.get("fallback"),
        "fallback_for": sensor.get("fallback_for"),

        "raw_value": raw_value,
        "value": value if usable else None,

        "status": status,
        "reason": sensor.get("reason"),
        "usable": usable,

        "collected_at": provider.get("collected_at"),
        "eligible_for_current_assessment": usable and fresh,

        "minimum": _number(sensor.get("minimum")),
        "maximum": _number(sensor.get("maximum")),
        "average": _number(sensor.get("average")),

        "samples": _nonnegative_int(sensor.get("samples")),
        "rejected_samples": _nonnegative_int(
            sensor.get("rejected_samples")
        ),
    }


def _normalize_gpu(gpu, provider):
    gpu = _mapping(gpu)

    return {
        "index": gpu.get("index"),
        "name": gpu.get("name"),
        "driver_version": gpu.get("driver_version"),

        "usage_percent": _normalize_metric(
            gpu.get("usage_percent"),
            "%",
            "gpu",
            provider,
        ),

        "temperature_c": _normalize_metric(
            gpu.get("temperature_c"),
            "°C",
            "gpu",
            provider,
        ),

        "vram_total_gb": _number(gpu.get("vram_total_gb")),
        "vram_used_gb": _number(gpu.get("vram_used_gb")),
        "vram_free_gb": _number(gpu.get("vram_free_gb")),

        "vram_usage_percent": _normalize_metric(
            gpu.get("vram_usage_percent"),
            "%",
            "gpu",
            provider,
        ),

        "power_watts": _normalize_metric(
            gpu.get("power_watts"),
            "W",
            "gpu",
            provider,
        ),

        "power_limit_watts": _number(
            gpu.get("power_limit_watts")
        ),

        "core_clock_mhz": _number(gpu.get("core_clock_mhz")),
        "memory_clock_mhz": _number(
            gpu.get("memory_clock_mhz")
        ),
        "fan_speed_percent": _number(
            gpu.get("fan_speed_percent")
        ),
    }


def _normalize_storage(storage):
    """Preserve StorageMonitor and StorageAnalyzer output."""
    storage = _mapping(storage)

    drives = [
        _detached(drive)
        for drive in _sequence(storage.get("drives"))
        if isinstance(drive, Mapping)
    ]

    errors = [
        _detached(error)
        for error in _sequence(storage.get("errors"))
    ]

    return {
        "version": storage.get("version"),
        "timestamp": storage.get("timestamp"),
        "provider": storage.get("provider"),
        "provider_available": (
            storage.get("provider_available")
            if isinstance(storage.get("provider_available"), bool)
            else None
        ),
        "total_devices": _nonnegative_int(
            storage.get("total_devices")
        ),
        "drives": drives,
        "errors": errors,
    }


def normalize_snapshot(snapshot):
    """Convert a MonitoringEngine snapshot into a stable input structure.

    No health status is assigned here. Provider availability, reading
    validity, and freshness remain separate pieces of evidence.
    """
    if not isinstance(snapshot, Mapping):
        raise TypeError("snapshot must be a mapping.")

    raw_providers = _mapping(snapshot.get("providers"))

    providers = {
        name: _normalize_provider(name, provider)
        for name, provider in raw_providers.items()
    }

    def provider_data(name):
        provider = _mapping(raw_providers.get(name))
        return _mapping(provider.get("data"))

    system = provider_data("system")
    cpu = _mapping(system.get("cpu"))
    memory = _mapping(system.get("memory"))

    gpu_provider = _mapping(raw_providers.get("gpu"))
    gpu_raw_data = gpu_provider.get("data")

    sensor_provider = _mapping(raw_providers.get("sensors"))
    sensor_data = provider_data("sensors")

    storage_data = provider_data("storage")

    sensors = [
        _normalize_sensor(sensor, sensor_provider)
        for sensor in _sequence(sensor_data.get("sensors"))
    ]

    # Support both a direct GPU list and a dictionary containing "gpus".
    if isinstance(gpu_raw_data, Mapping):
        gpu_list = _sequence(gpu_raw_data.get("gpus"))
    else:
        gpu_list = _sequence(gpu_raw_data)

    gpus = [
        _normalize_gpu(gpu, gpu_provider)
        for gpu in gpu_list
    ]

    return {
        "normalizer_version": NORMALIZER_VERSION,
        "source": "MonitoringEngine",

        "schema_version": snapshot.get("schema_version"),
        "engine_version": snapshot.get("engine_version"),
        "sequence": snapshot.get("sequence"),
        "timestamp": snapshot.get("timestamp"),

        "administrator": snapshot.get("administrator"),
        "monitoring_mode": snapshot.get("monitoring_mode"),

        "providers": providers,

        "measurements": {
            "cpu_usage_percent": _normalize_metric(
                cpu.get("usage_percent"),
                "%",
                "system",
                raw_providers.get("system", {}),
            ),

            "memory_usage_percent": _normalize_metric(
                memory.get("usage_percent"),
                "%",
                "system",
                raw_providers.get("system", {}),
            ),
        },

        "gpus": gpus,
        "sensors": sensors,

        "storage": _normalize_storage(storage_data),

        "sensor_capabilities": _detached(
            _mapping(sensor_data.get("capabilities"))
        ),

        "sensor_diagnostics": {
            "cpu_access_suspect": sensor_data.get(
                "cpu_access_suspect"
            ),

            "cpu_access_suspect_ids": _detached(
                _sequence(
                    sensor_data.get("cpu_access_suspect_ids")
                )
            ),

            "administrator": sensor_data.get("administrator"),
            "monitoring_mode": sensor_data.get("monitoring_mode"),

            "provider_availability": _detached(
                _mapping(sensor_data.get("providers"))
            ),

            "counts": {
                "total": _nonnegative_int(
                    sensor_data.get("total_sensors")
                ),
                "valid": _nonnegative_int(
                    sensor_data.get("valid_sensors")
                ),
                "suspicious": _nonnegative_int(
                    sensor_data.get("suspicious_sensors")
                ),
                "invalid": _nonnegative_int(
                    sensor_data.get("invalid_sensors")
                ),
                "unavailable": _nonnegative_int(
                    sensor_data.get("unavailable_sensors")
                ),
                "fallback": _nonnegative_int(
                    sensor_data.get("fallback_sensors")
                ),
            },

            "warnings": _detached(
                _sequence(sensor_data.get("warnings"))
            ),

            "errors": _detached(
                _sequence(sensor_data.get("errors"))
            ),
        },
    }
