"""Central, single-thread-owned coordinator for PC Health Monitor.

All providers retain their existing implementations. Call poll() repeatedly
from the SAME thread that creates the engine; never from a GUI event handler.
"""
import ctypes
import importlib
import json
import math
import threading
import time
from copy import deepcopy
from datetime import datetime


def timestamp():
    return datetime.now().astimezone().isoformat()


def administrator():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


class MonitoringEngine:
    VERSION = "1.0"
    # Storage SMART queries may wake disks; do not run each second.
    DEFAULT_INTERVALS = {
        "system": 1.0, "gpu": 1.0, "processes": 1.0, "rates": 1.0,
        "sensors": 2.0, "hardware": 60.0, "storage": 300.0,
    }
    # name: module, class, collection method
    PROVIDERS = {
        "system": ("core.system_monitor", "SystemMonitor", "get_all_metrics"),
        "gpu": ("core.gpu_monitor", "GPUMonitor", "get_gpu_info"),
        "processes": ("core.process_monitor", "ProcessMonitor", "get_process_summary"),
        "rates": ("core.rate_monitor", "RateMonitor", "get_rates"),
        "sensors": ("core.sensor_monitor", "SensorMonitor", "get_sensor_summary"),
        "hardware": ("core.hardware_monitor", "HardwareMonitor", "get_all_hardware"),
        "storage": ("core.storage_monitor", "StorageMonitor", "get_all_storage_health"),
    }

    def __init__(self, intervals=None, factories=None, clock=None, top_processes=5):
        self._clock = clock or time.monotonic
        self._owner = threading.get_ident()
        self._closed = False
        self._polling = False
        self.is_admin = administrator()
        self.monitoring_mode = "ADVANCED" if self.is_admin else "STANDARD"
        self.intervals = dict(self.DEFAULT_INTERVALS)
        if intervals:
            if set(intervals) - set(self.intervals):
                raise ValueError("Unknown provider interval.")
            self.intervals.update(intervals)
        for name, value in self.intervals.items():
            if (isinstance(value, bool) or not isinstance(value, (int, float))
                    or not math.isfinite(value) or value <= 0):
                raise ValueError(f"Invalid interval for {name}.")
        if type(top_processes) is not int or top_processes < 1:
            raise ValueError("top_processes must be a positive integer.")
        self.top_processes = top_processes
        self._factories = dict(factories or {})
        if set(self._factories) - set(self.PROVIDERS):
            raise ValueError("Unknown provider factory.")
        self._instances = {}
        self._states = {
            name: dict(status="NOT_COLLECTED", data=None, collected_at=None,
                       last_attempt_at=None, sampled_mono=None, next_due=None,
                       duration_seconds=None, error=None, attempts=0, successful_samples=0)
            for name in self.PROVIDERS
        }
        self.sequence = 0
        self.cleanup_errors = []

    def _check_thread(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("Create, poll and close this engine on the same thread.")

    def _create(self, name):
        if name in self._factories:
            return self._factories[name]()
        module_name, cls, _ = self.PROVIDERS[name]
        return getattr(importlib.import_module(module_name), cls)()

    @staticmethod
    def _json_copy(data):
        # Strict JSON protects the future SQLite layer against NaN/Infinity
        # and accidental COM or .NET object leakage.
        return json.loads(json.dumps(data, allow_nan=False))

    @staticmethod
    def _classify(name, data):
        """Provider availability, not the health of the hardware."""
        if name == "gpu":
            return "OK" if data else "UNAVAILABLE"
        if name == "storage":
            if not data.get("provider_available", False):
                return "UNAVAILABLE"
            drives = data.get("drives", [])
            if not drives:
                return "UNAVAILABLE"
            if data.get("errors") or any(
                    d.get("collection_status") != "COMPLETE" for d in drives):
                return "DEGRADED"
        elif name == "sensors":
            if not data.get("valid_sensors", 0):
                return "UNAVAILABLE"
            if (data.get("errors") or data.get("warnings")
                    or data.get("suspicious_sensors", 0)
                    or data.get("invalid_sensors", 0)
                    or data.get("unavailable_sensors", 0)):
                return "DEGRADED"
        elif name == "hardware":
            if data.get("errors"):
                return "DEGRADED"
            if not any(data.get(k) for k in ("cpu", "motherboard", "storage", "operating_system")):
                return "UNAVAILABLE"
        return "OK"

    def _discard(self, name):
        obj = self._instances.pop(name, None)
        if obj is not None:
            try:
                close = getattr(obj, "close", None)
                if callable(close):
                    close()
            except Exception as exc:
                self.cleanup_errors.append({"provider": name, "error": str(exc)})

    def _collect(self, name):
        state = self._states[name]
        start = self._clock()
        state["last_attempt_at"] = timestamp()
        state["attempts"] += 1
        try:
            if name not in self._instances:
                self._instances[name] = self._create(name)
            obj = self._instances[name]
            # NVML initialization may return an object without usable access.
            if name == "gpu" and getattr(obj, "available", True) is False:
                raise RuntimeError(getattr(obj, "error", None) or "NVML unavailable.")
            method = getattr(obj, self.PROVIDERS[name][2])
            result = method(limit=self.top_processes) if name == "processes" else method()
            expected = list if name == "gpu" else dict
            if not isinstance(result, expected):
                raise TypeError(f"{name} returned {type(result).__name__}, expected {expected.__name__}")
            data = self._json_copy(result)
            status = self._classify(name, data)
            state.update(status=status, data=data, collected_at=timestamp(),
                         sampled_mono=self._clock(), error=None)
            if status in ("OK", "DEGRADED"):
                state["successful_samples"] += 1
            # Retry missing executable / missing GPU access on a later poll.
            if status == "UNAVAILABLE" and name in ("storage", "gpu"):
                self._discard(name)
        except Exception as exc:
            # Preserve the last successful response, but label it stale.
            state["status"] = "ERROR"
            state["error"] = f"{type(exc).__name__}: {exc}"
            # Restart failed providers on the next due attempt.
            self._discard(name)
        finally:
            end = self._clock()
            state["duration_seconds"] = round(max(0, end - start), 3)
            state["next_due"] = end + self.intervals[name]

    def poll(self, refresh_inventory=False):
        """Collect due providers, returning a detached, strictly JSON snapshot.

        The first snapshot establishes baselines. Rate/CPU metrics may need
        a second sample. Subsequent calls reuse cached slower responses.
        refresh_inventory=True refreshes hardware and SMART, not fast counters.
        """
        self._check_thread()
        if self._closed:
            raise RuntimeError("MonitoringEngine is closed.")
        if self._polling:
            raise RuntimeError("Re-entrant poll is not supported.")
        self._polling = True
        start = self._clock()
        attempted = set()
        try:
            for name in self.PROVIDERS:
                due = self._states[name]["next_due"]
                if (due is None or self._clock() >= due
                        or (refresh_inventory and name in ("hardware", "storage"))):
                    self._collect(name)
                    attempted.add(name)
            end = self._clock()
            providers = {}
            for name, state in self._states.items():
                sample_time = state["sampled_mono"]
                age = None if sample_time is None else round(max(0, end - sample_time), 3)
                stale = bool(state["data"] is not None and
                             (state["status"] == "ERROR" or
                              (age is not None and age > self.intervals[name] * 2)))
                providers[name] = {
                    "status": state["status"],
                    "fresh": name in attempted and state["status"] != "ERROR",
                    "attempted": name in attempted,
                    "stale": stale,
                    "collected_at": state["collected_at"],
                    "last_attempt_at": state["last_attempt_at"],
                    "age_seconds": age,
                    "interval_seconds": self.intervals[name],
                    "duration_seconds": state["duration_seconds"],
                    "attempts": state["attempts"],
                    "successful_samples": state["successful_samples"],
                    "error": state["error"],
                    "data": state["data"],
                }
            self.sequence += 1
            counts = {s: sum(p["status"] == s for p in providers.values())
                      for s in ("OK", "DEGRADED", "UNAVAILABLE", "ERROR", "NOT_COLLECTED")}
            snapshot = {
                "schema_version": 1, "engine_version": self.VERSION,
                "sequence": self.sequence, "timestamp": timestamp(),
                "administrator": self.is_admin, "monitoring_mode": self.monitoring_mode,
                "collection_duration_seconds": round(max(0, end - start), 3),
                "provider_counts": counts, "providers": providers,
                "overview": self._overview(providers),
                # Event lists must only be interpreted once per fresh valid sample.
                "process_events": self._events(providers["processes"],
                                               ("started_pids", "stopped_pids", "reused_pids")),
                "device_events": self._device_events(providers["rates"]),
                "cleanup_errors": self.cleanup_errors,
            }
            return deepcopy(snapshot)
        finally:
            self._polling = False

    @staticmethod
    def _events(provider, keys):
        if (not provider["fresh"] or provider["stale"]
                or provider["status"] not in ("OK", "DEGRADED")):
            return None
        return {key: provider["data"].get(key, []) for key in keys}

    @staticmethod
    def _device_events(provider):
        if (not provider["fresh"] or provider["stale"]
                or provider["status"] not in ("OK", "DEGRADED")):
            return None
        data = provider["data"]
        return {
            "added_disks": data.get("disk", {}).get("added_devices", []),
            "removed_disks": data.get("disk", {}).get("removed_devices", []),
            "added_adapters": data.get("network", {}).get("added_adapters", []),
            "removed_adapters": data.get("network", {}).get("removed_adapters", []),
        }

    @staticmethod
    def _overview(providers):
        """Prefer existing system/NVML metrics; never guess disk/GPU identity."""
        def available(name):
            p = providers[name]
            return p["status"] in ("OK", "DEGRADED") and not p["stale"]
        def data(name):
            return providers[name]["data"] if available(name) else None
        def metric(provider, value, unit):
            return {"value": value, "unit": unit, "source": provider if value is not None else None,
                    "collected_at": providers[provider]["collected_at"] if value is not None else None}
        system = data("system") or {}
        sensor = data("sensors") or {}
        rates = data("rates") or {}
        processes = data("processes") or {}
        storage = data("storage")
        # Only package/Tctl/Tdie/CPU Total-like exact names; do not substitute
        # CCD, SoC, motherboard, or unknown temperature readings.
        cpu_temp = None
        readings = sensor.get("temperatures", [])
        priorities = ("core (tctl/tdie)", "cpu package", "cpu (tctl/tdie)", "cpu package temperature")
        cpu_ids = {s.get("hardware_id") for s in readings
                   if str(s.get("hardware_type", "")).lower() == "cpu"}
        if len(cpu_ids) == 1:
            for label in priorities:
                match = next((s for s in readings if s.get("usable")
                              and s.get("value") is not None
                              and str(s.get("hardware_type", "")).lower() == "cpu"
                              and str(s.get("sensor_name", "")).lower() == label), None)
                if match is not None:
                    cpu_temp = match["value"]
                    break
        # Multiple NVIDIA cards remain an array; never sum VRAM percentages.
        gpu = data("gpu")
        return {
            "cpu_usage_percent": metric("system", system.get("cpu", {}).get("usage_percent"), "%"),
            "memory_usage_percent": metric("system", system.get("memory", {}).get("usage_percent"), "%"),
            "cpu_temperature_c": metric("sensors", cpu_temp, "°C"),
            "disk_read_mib_s": metric("rates", rates.get("disk", {}).get("total_read_mib_s"), "MiB/s"),
            "disk_write_mib_s": metric("rates", rates.get("disk", {}).get("total_write_mib_s"), "MiB/s"),
            "network_upload_mib_s": metric("rates", rates.get("network", {}).get("total_upload_mib_s"), "MiB/s"),
            "network_download_mib_s": metric("rates", rates.get("network", {}).get("total_download_mib_s"), "MiB/s"),
            "process_count": metric("processes", processes.get("total_processes"), "count"),
            "gpus": gpu,
            "storage_health": [
                {"device": d.get("device"), "model": d.get("model"),
                 "health_status": d.get("health_status"), "collection_status": d.get("collection_status")}
                for d in storage.get("drives", [])
            ] if storage is not None else None,
        }

    def close(self):
        self._check_thread()
        if self._closed:
            return
        self._closed = True
        # Sensor and GPU monitors each own their NVML initialization. Close
        # in reverse order; never call shutdown on another provider's behalf.
        for name in reversed(list(self._instances)):
            self._discard(name)

    def __enter__(self):
        self._check_thread()
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
