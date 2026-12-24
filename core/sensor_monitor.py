import sys
import math
import ctypes
from pathlib import Path
from datetime import datetime
from collections import Counter

import psutil

from core.sensor_validator import SensorValidator


class SensorMonitor:

    VERSION = "1.2"
    RECOVERY_SAMPLES = 2

    SENSOR_UNITS = {
        "Temperature": "°C",
        "Fan": "RPM",
        "Voltage": "V",
        "Power": "W",
        "Clock": "MHz",
        "Load": "%",
        "Control": "%",
        "Level": "%",
        "Data": "GB",
        "SmallData": "MB",
        "Throughput": "B/s",
        "Current": "A",
        "Frequency": "Hz",
        "Energy": "mWh",
        "TimeSpan": "s",
        "Factor": "",
        "Flow": "L/h"
    }

    # ==========================================
    # INITIALIZATION
    # ==========================================

    def __init__(self):

        self.computer = None
        self.nvml = None

        self.statistics = {}
        self.cpu_access_state = {}
        self.errors = []
        self.initialization_errors = []

        self.initialized = False
        self.lhm_available = False
        self.nvml_available = False

        self.is_admin = self.check_admin()

        self.monitoring_mode = (
            "ADVANCED" if self.is_admin else "STANDARD"
        )

        self.project_root = (
            Path(__file__).resolve().parent.parent
        )

        self.library_path = (
            self.project_root
            / "libs"
            / "LibreHardwareMonitor"
        )

        self.dll_path = (
            self.library_path
            / "LibreHardwareMonitorLib.dll"
        )

        # Initialize CPU utilization counter
        psutil.cpu_percent(interval=None)

        self.initialize()


    # ==========================================
    # PERMISSION DETECTION
    # ==========================================

    @staticmethod
    def check_admin():

        try:
            return bool(
                ctypes.windll.shell32.IsUserAnAdmin()
            )

        except Exception:
            return False


    # ==========================================
    # PROVIDER INITIALIZATION
    # ==========================================

    def initialize(self):

        if self.initialized:
            return

        self.initialization_errors = []
        self.cpu_access_state.clear()

        self.initialize_lhm()
        self.initialize_nvml()

        self.initialized = True


    def initialize_lhm(self):

        try:

            if not self.dll_path.is_file():

                raise FileNotFoundError(
                    str(self.dll_path)
                )

            library_directory = str(
                self.library_path
            )

            if library_directory not in sys.path:

                sys.path.append(
                    library_directory
                )

            import clr

            clr.AddReference(
                str(self.dll_path)
            )

            from LibreHardwareMonitor.Hardware import Computer  # pyright: ignore[reportMissingImports]

            self.computer = Computer()

            self.computer.IsCpuEnabled = True
            self.computer.IsGpuEnabled = True
            self.computer.IsMemoryEnabled = True
            self.computer.IsMotherboardEnabled = True
            self.computer.IsStorageEnabled = True
            self.computer.IsNetworkEnabled = True
            self.computer.IsControllerEnabled = True

            self.computer.Open()

            self.lhm_available = True

        except Exception as error:

            self.lhm_available = False

            self.initialization_errors.append({
                "source": "LibreHardwareMonitor",
                "error": str(error)
            })

            if self.computer is not None:

                try:
                    self.computer.Close()
                except Exception:
                    pass

                self.computer = None


    def initialize_nvml(self):

        try:

            import pynvml

            pynvml.nvmlInit()

            self.nvml = pynvml
            self.nvml_available = True

        except Exception as error:

            self.nvml_available = False

            self.initialization_errors.append({
                "source": "NVML",
                "error": str(error)
            })


    # ==========================================
    # SAFE NUMERIC CONVERSION
    # ==========================================

    @staticmethod
    def safe_float(value):

        if value is None:
            return None

        try:

            number = float(value)

            if not math.isfinite(number):
                return None

            return number

        except (
            ValueError,
            TypeError,
            OverflowError
        ):

            return None


    # ==========================================
    # STATISTICS ENGINE
    # ==========================================

    def update_statistics(
        self,
        identifier,
        value,
        usable
    ):

        if identifier not in self.statistics:

            self.statistics[identifier] = {
                "minimum": None,
                "maximum": None,
                "total": 0.0,
                "samples": 0,
                "rejected_samples": 0
            }

        stats = self.statistics[identifier]

        if usable and value is not None:

            if stats["minimum"] is None:
                stats["minimum"] = value

            else:
                stats["minimum"] = min(
                    stats["minimum"],
                    value
                )

            if stats["maximum"] is None:
                stats["maximum"] = value

            else:
                stats["maximum"] = max(
                    stats["maximum"],
                    value
                )

            stats["total"] += value
            stats["samples"] += 1

        else:

            stats["rejected_samples"] += 1

        average = None

        if stats["samples"] > 0:

            average = (
                stats["total"]
                / stats["samples"]
            )

        return {
            "minimum": self.round_value(
                stats["minimum"]
            ),

            "maximum": self.round_value(
                stats["maximum"]
            ),

            "average": self.round_value(
                average
            ),

            "samples": stats["samples"],

            "rejected_samples":
                stats["rejected_samples"]
        }


    @staticmethod
    def round_value(value):

        if value is None:
            return None

        return round(value, 3)


    # ==========================================
    # SENSOR VALIDATION AND RECORD CREATION
    # ==========================================

    def create_sensor_record(
        self,
        hardware_name,
        hardware_type,
        hardware_id,
        sensor_name,
        sensor_id,
        sensor_type,
        raw_value,
        source,
        cpu_usage=None,
        fallback=False,
        fallback_for=None,
        cpu_access_suspect=False
    ):

        value = self.safe_float(raw_value)

        validation = SensorValidator.validate(
            sensor_type=sensor_type,
            value=raw_value,
            hardware_type=hardware_type,
            sensor_name=sensor_name,
            cpu_usage=cpu_usage
        )

        # Reject potentially unreliable low-level
        # CPU readings when multiple access-related
        # sensor failures occur together.

        if (
            cpu_access_suspect
            and hardware_type.lower() == "cpu"
            and source == "LibreHardwareMonitor"
            and sensor_type in (
                "Voltage",
                "Power",
                "Clock",
                "Factor",
                "Temperature",
                "Current"
            )
            and validation["status"] == "VALID"
        ):

            validation = {
                "status": "SUSPICIOUS",
                "reason": (
                    "Low-level CPU telemetry "
                    "may be unreliable."
                ),
                "usable": False
            }

        # Keep provider statistics separate.
        statistics_id = (
            f"{source}:{sensor_id}"
        )

        stats = self.update_statistics(
            statistics_id,
            value,
            validation["usable"]
        )

        return {
            "hardware_name": hardware_name,
            "hardware_type": hardware_type,
            "hardware_id": hardware_id,

            "sensor_name": sensor_name,
            "sensor_id": sensor_id,
            "sensor_type": sensor_type,

            "unit": self.SENSOR_UNITS.get(
                sensor_type,
                ""
            ),

            "source": source,
            "fallback": fallback,
            "fallback_for": fallback_for,

            "raw_value": self.round_value(value),

            "value": (
                self.round_value(value)
                if validation["usable"]
                else None
            ),

            "status": validation["status"],
            "reason": validation["reason"],
            "usable": validation["usable"],

            "minimum": stats["minimum"],
            "maximum": stats["maximum"],
            "average": stats["average"],
            "samples": stats["samples"],

            "rejected_samples":
                stats["rejected_samples"]
        }


    # ==========================================
    # LIBREHARDWAREMONITOR COLLECTION
    # ==========================================

    def read_hardware(self, hardware):

        raw_sensors = []

        try:

            hardware.Update()

        except Exception as error:

            self.errors.append({
                "source": str(hardware.Name),
                "error": str(error)
            })

            return raw_sensors

        for sensor in hardware.Sensors:

            try:

                raw_sensors.append({

                    "hardware_name":
                        str(hardware.Name),

                    "hardware_type":
                        str(hardware.HardwareType),

                    "hardware_id":
                        str(hardware.Identifier),

                    "sensor_name":
                        str(sensor.Name),

                    "sensor_id":
                        str(sensor.Identifier),

                    "sensor_type":
                        str(sensor.SensorType),

                    "raw_value":
                        sensor.Value
                })

            except Exception as error:

                self.errors.append({
                    "source": str(hardware.Name),
                    "error": str(error)
                })

        for subhardware in hardware.SubHardware:

            raw_sensors.extend(
                self.read_hardware(subhardware)
            )

        return raw_sensors


    def collect_lhm_sensors(self):

        if not self.lhm_available:
            return []

        raw_sensors = []

        try:

            for hardware in self.computer.Hardware:

                raw_sensors.extend(
                    self.read_hardware(hardware)
                )

        except Exception as error:

            self.errors.append({
                "source": "LibreHardwareMonitor",
                "error": str(error)
            })

        return raw_sensors


    # ==========================================
    # CPU HARDWARE ACCESS DIAGNOSTICS
    # ==========================================

    def detect_cpu_access_problem(self, raw_sensors, cpu_usage):
        """Track correlated CPU failures per hardware ID.

        Enter suspect state immediately; require two consecutive healthy
        samples to recover. Missing data or idle load alone cannot clear it.
        """
        groups = {}
        for sensor in raw_sensors:
            if sensor["hardware_type"].lower() == "cpu":
                groups.setdefault(sensor["hardware_id"], []).append(sensor)

        # Missing CPU groups cannot prove recovery.
        for hardware_id, state in self.cpu_access_state.items():
            if hardware_id not in groups:
                state["healthy_streak"] = 0

        for hardware_id, sensors in groups.items():
            state = self.cpu_access_state.setdefault(
                hardware_id, {"suspect": False, "healthy_streak": 0}
            )
            signals = {"temperature": [], "package": [], "clock": []}

            for sensor in sensors:
                sensor_type = sensor["sensor_type"]
                name = sensor["sensor_name"].lower()
                value = self.safe_float(sensor["raw_value"])

                if sensor_type == "Temperature":
                    signals["temperature"].append(value)
                elif sensor_type == "Power" and "package" in name:
                    signals["package"].append(value)
                elif (sensor_type == "Clock" and "average" in name
                      and "effective" not in name):
                    signals["clock"].append(value)

            def zero_only(values):
                known = [v for v in values if v is not None]
                return bool(known) and all(v == 0 for v in known)

            zero_categories = sum(
                zero_only(values) for values in signals.values()
            )
            # The observed 0°C / 0 W / 0 MHz pattern is suspect
            # even while the processor is idle.
            failed = zero_categories >= 2

            if failed:
                state["suspect"] = True
                state["healthy_streak"] = 0
                continue

            if state["suspect"]:
                # Require a plausible temperature and positive frequency
                # or package power. An incomplete scan is not recovery.
                healthy_temp = any(
                    v is not None and 0 < v <= 150
                    for v in signals["temperature"]
                )
                healthy_other = any(
                    v is not None and v > 0
                    for category in ("package", "clock")
                    for v in signals[category]
                )
                healthy = healthy_temp and healthy_other and zero_categories == 0

                if healthy:
                    state["healthy_streak"] += 1
                    if state["healthy_streak"] >= self.RECOVERY_SAMPLES:
                        state["suspect"] = False
                        state["healthy_streak"] = 0
                else:
                    state["healthy_streak"] = 0

        return any(state["suspect"] for state in self.cpu_access_state.values())


    # ==========================================
    # SENSOR SEARCH
    # ==========================================

    @staticmethod
    def has_valid_sensor(
        sensors,
        hardware_type,
        sensor_type,
        name_contains=None
    ):

        for sensor in sensors:

            if (
                sensor["hardware_type"].lower()
                != hardware_type.lower()
            ):
                continue

            if sensor["sensor_type"] != sensor_type:
                continue

            if not sensor["usable"]:
                continue

            if name_contains is not None:

                if (
                    name_contains.lower()
                    not in sensor["sensor_name"].lower()
                ):
                    continue

            return True

        return False


    @staticmethod
    def has_cpu_frequency(sensors):
        """A zero effective clock at idle is not a frequency fallback."""
        return any(
            sensor["hardware_type"].lower() == "cpu"
            and sensor["sensor_type"] == "Clock"
            and sensor["usable"]
            and sensor["value"] is not None
            and sensor["value"] > 0
            and ("average" in sensor["sensor_name"].lower()
                 or sensor["source"] == "psutil")
            and "effective" not in sensor["sensor_name"].lower()
            for sensor in sensors
        )


    # ==========================================
    # PSUTIL FALLBACK ENGINE
    # ==========================================

    def collect_psutil_fallback(
        self,
        sensors,
        cpu_usage
    ):

        fallback_sensors = []

        def add_sensor(
            hardware_name,
            hardware_type,
            sensor_name,
            sensor_id,
            sensor_type,
            value,
            fallback_for
        ):

            fallback_sensors.append(
                self.create_sensor_record(

                    hardware_name=hardware_name,

                    hardware_type=hardware_type,

                    hardware_id=(
                        f"/psutil/{hardware_type.lower()}"
                    ),

                    sensor_name=sensor_name,
                    sensor_id=sensor_id,
                    sensor_type=sensor_type,
                    raw_value=value,

                    source="psutil",
                    cpu_usage=cpu_usage,
                    fallback=True,
                    fallback_for=fallback_for
                )
            )

        # CPU utilization
        if not self.has_valid_sensor(
            sensors,
            "Cpu",
            "Load",
            "CPU Total"
        ):

            add_sensor(
                "System CPU",
                "Cpu",
                "CPU Total",
                "/psutil/cpu/load",
                "Load",
                cpu_usage,
                "CPU utilization"
            )

        # CPU frequency
        if not self.has_cpu_frequency(sensors):

            try:

                frequency = psutil.cpu_freq()

                value = (
                    frequency.current
                    if frequency is not None
                    and frequency.current > 0
                    else None
                )

                add_sensor(
                    "System CPU",
                    "Cpu",
                    "Reported CPU Frequency",
                    "/psutil/cpu/frequency",
                    "Clock",
                    value,
                    "CPU frequency"
                )

            except Exception as error:

                self.errors.append({
                    "source": "psutil CPU",
                    "error": str(error)
                })

        # RAM utilization
        if not self.has_valid_sensor(
            sensors,
            "Memory",
            "Load",
            "memory"
        ):

            try:

                memory = psutil.virtual_memory()

                add_sensor(
                    "System Memory",
                    "Memory",
                    "Memory Usage",
                    "/psutil/memory/load",
                    "Load",
                    memory.percent,
                    "RAM utilization"
                )

            except Exception as error:

                self.errors.append({
                    "source": "psutil Memory",
                    "error": str(error)
                })

        return fallback_sensors


    # ==========================================
    # NVIDIA NVML FALLBACK ENGINE
    # ==========================================

    def safe_nvml_read(self, function):

        try:
            return function()

        except Exception:
            return None


    def collect_nvml_fallback(self, sensors):

        if not self.nvml_available:
            return []

        nvml = self.nvml

        fallback_sensors = []

        try:

            count = nvml.nvmlDeviceGetCount()

            for index in range(count):

                handle = (
                    nvml.nvmlDeviceGetHandleByIndex(
                        index
                    )
                )

                gpu_name = nvml.nvmlDeviceGetName(
                    handle
                )

                if isinstance(gpu_name, bytes):
                    gpu_name = gpu_name.decode(
                        errors="replace"
                    )

                gpu_name = str(gpu_name)

                # Match by model name only when
                # there is a single NVIDIA GPU.
                matching_sensors = []

                if count == 1:

                    matching_sensors = [

                        sensor for sensor in sensors

                        if (
                            sensor["hardware_type"]
                            .lower() == "gpunvidia"
                        )
                    ]

                # With multiple GPUs, keep NVML
                # readings independently identified.

                def add_sensor(
                    sensor_name,
                    sensor_type,
                    suffix,
                    value
                ):

                    fallback_sensors.append(
                        self.create_sensor_record(

                            hardware_name=gpu_name,

                            hardware_type="GpuNvidia",

                            hardware_id=(
                                f"/nvml/gpu/{index}"
                            ),

                            sensor_name=sensor_name,

                            sensor_id=(
                                f"/nvml/gpu/{index}/{suffix}"
                            ),

                            sensor_type=sensor_type,

                            raw_value=value,

                            source="NVML",

                            fallback=True,

                            fallback_for=sensor_name
                        )
                    )

                def has_sensor(sensor_type, name):

                    return self.has_valid_sensor(
                        matching_sensors,
                        "GpuNvidia",
                        sensor_type,
                        name
                    )

                # GPU core temperature
                if not has_sensor(
                    "Temperature",
                    "GPU Core"
                ):

                    temperature = self.safe_nvml_read(
                        lambda: nvml.nvmlDeviceGetTemperature(
                            handle,
                            nvml.NVML_TEMPERATURE_GPU
                        )
                    )

                    add_sensor(
                        "GPU Core",
                        "Temperature",
                        "temperature",
                        temperature
                    )

                # GPU utilization
                if not has_sensor(
                    "Load",
                    "GPU Core"
                ):

                    utilization = self.safe_nvml_read(
                        lambda: nvml.nvmlDeviceGetUtilizationRates(
                            handle
                        ).gpu
                    )

                    add_sensor(
                        "GPU Core",
                        "Load",
                        "load",
                        utilization
                    )

                # GPU power
                if not has_sensor(
                    "Power",
                    "GPU Package"
                ):

                    power = self.safe_nvml_read(
                        lambda: nvml.nvmlDeviceGetPowerUsage(
                            handle
                        ) / 1000
                    )

                    add_sensor(
                        "GPU Power",
                        "Power",
                        "power",
                        power
                    )

                # GPU core clock
                if not has_sensor(
                    "Clock",
                    "GPU Core"
                ):

                    clock = self.safe_nvml_read(
                        lambda: nvml.nvmlDeviceGetClockInfo(
                            handle,
                            nvml.NVML_CLOCK_GRAPHICS
                        )
                    )

                    add_sensor(
                        "GPU Core",
                        "Clock",
                        "core_clock",
                        clock
                    )

                # GPU memory clock
                if not has_sensor(
                    "Clock",
                    "GPU Memory"
                ):

                    memory_clock = self.safe_nvml_read(
                        lambda: nvml.nvmlDeviceGetClockInfo(
                            handle,
                            nvml.NVML_CLOCK_MEM
                        )
                    )

                    add_sensor(
                        "GPU Memory",
                        "Clock",
                        "memory_clock",
                        memory_clock
                    )

        except Exception as error:

            self.errors.append({
                "source": "NVML",
                "error": str(error)
            })

        return fallback_sensors


    # ==========================================
    # HARDWARE CAPABILITY DETECTION
    # ==========================================

    def get_capabilities(self, sensors):

        def available(
            hardware_type,
            sensor_type,
            name=None
        ):

            return self.has_valid_sensor(
                sensors,
                hardware_type,
                sensor_type,
                name
            )

        return {

            "cpu_utilization":
                available("Cpu", "Load", "CPU Total"),

            "cpu_temperature":
                available("Cpu", "Temperature"),

            "cpu_frequency":
                self.has_cpu_frequency(sensors),

            "cpu_package_power":
                available("Cpu", "Power", "Package"),

            "cpu_voltage":
                available("Cpu", "Voltage"),

            "gpu_temperature":
                available("GpuNvidia", "Temperature"),

            "gpu_utilization":
                available("GpuNvidia", "Load"),

            "gpu_power":
                available("GpuNvidia", "Power"),

            "gpu_frequency":
                available("GpuNvidia", "Clock"),

            "memory_utilization":
                available("Memory", "Load"),

            "fan_speed":
                any(
                    sensor["sensor_type"] == "Fan"
                    and sensor["usable"]
                    for sensor in sensors
                ),

            "motherboard_fan_speed":
                available("Motherboard", "Fan")
                or available("SuperIO", "Fan"),

            "storage_temperature":
                available("Storage", "Temperature")
        }


    # ==========================================
    # DIAGNOSTIC WARNINGS
    # ==========================================

    def get_warnings(
        self,
        capabilities,
        cpu_access_suspect
    ):

        warnings = []

        if not self.is_admin:

            warnings.append(
                "Standard user mode: some low-level "
                "hardware sensors may be restricted."
            )

        if not self.lhm_available:

            warnings.append(
                "LibreHardwareMonitor is unavailable. "
                "Alternative providers will be used "
                "where supported."
            )

        if cpu_access_suspect:

            warnings.append(
                "Multiple CPU sensors returned "
                "unreliable readings. Low-level CPU telemetry is "
                "suspect until two healthy scans confirm recovery."
            )

        if not capabilities["cpu_temperature"]:

            warnings.append(
                "CPU temperature is unavailable. "
                "No supported fallback provider."
            )

        if not capabilities["cpu_package_power"]:

            warnings.append(
                "CPU package power is unavailable."
            )

        if not capabilities["cpu_frequency"]:

            warnings.append(
                "CPU frequency is unavailable."
            )

        return warnings


    # ==========================================
    # UNIFIED SENSOR COLLECTION
    # ==========================================

    def get_all_sensors(self):

        if not self.initialized:

            raise RuntimeError(
                "Sensor monitor is not initialized."
            )

        self.errors = (
            self.initialization_errors.copy()
        )

        try:

            cpu_usage = psutil.cpu_percent(
                interval=None
            )

        except Exception as error:

            cpu_usage = None

            self.errors.append({
                "source": "psutil",
                "error": str(error)
            })

        raw_sensors = self.collect_lhm_sensors()

        cpu_access_suspect = (
            self.detect_cpu_access_problem(
                raw_sensors,
                cpu_usage
            )
        )

        sensors = []

        # Validate LibreHardwareMonitor readings.
        for raw in raw_sensors:

            record = self.create_sensor_record(
                **raw,
                source="LibreHardwareMonitor",
                cpu_usage=cpu_usage,
                cpu_access_suspect=self.cpu_access_state.get(
                    raw["hardware_id"], {}
                ).get("suspect", False)
            )

            sensors.append(record)

        # Collect alternative readings.
        sensors.extend(
            self.collect_psutil_fallback(
                sensors,
                cpu_usage
            )
        )

        sensors.extend(
            self.collect_nvml_fallback(sensors)
        )

        capabilities = self.get_capabilities(
            sensors
        )

        status_counts = Counter(
            sensor["status"]
            for sensor in sensors
        )

        warnings = self.get_warnings(
            capabilities,
            cpu_access_suspect
        )

        return {

            "version": self.VERSION,

            "timestamp":
                datetime.now()
                .astimezone()
                .isoformat(),

            "administrator": self.is_admin,

            "monitoring_mode":
                self.monitoring_mode,

            "providers": {
                "LibreHardwareMonitor":
                    self.lhm_available,

                "psutil": True,

                "NVML":
                    self.nvml_available
            },

            "cpu_access_suspect":
                cpu_access_suspect,

            "cpu_access_suspect_ids": sorted(
                hardware_id for hardware_id, state
                in self.cpu_access_state.items() if state["suspect"]
            ),

            "total_sensors": len(sensors),

            "available_sensors":
                status_counts.get("VALID", 0),

            "valid_sensors":
                status_counts.get("VALID", 0),

            "suspicious_sensors":
                status_counts.get("SUSPICIOUS", 0),

            "invalid_sensors":
                status_counts.get("INVALID", 0),

            "unavailable_sensors":
                status_counts.get("UNAVAILABLE", 0),

            "fallback_sensors": sum(
                sensor["fallback"]
                for sensor in sensors
            ),

            "capabilities": capabilities,

            "sensors": sensors,

            "warnings": warnings,

            "errors": self.errors.copy()
        }


    # ==========================================
    # SENSOR FILTERING
    # ==========================================

    @staticmethod
    def filter_sensors(
        sensors,
        sensor_type=None,
        hardware_type=None,
        status=None
    ):

        results = []

        for sensor in sensors:

            if (
                sensor_type is not None
                and sensor["sensor_type"] != sensor_type
            ):
                continue

            if (
                hardware_type is not None
                and sensor["hardware_type"] != hardware_type
            ):
                continue

            if (
                status is not None
                and sensor["status"] != status
            ):
                continue

            results.append(sensor)

        return results


    # ==========================================
    # SENSOR SUMMARY
    # ==========================================

    def get_sensor_summary(self):

        data = self.get_all_sensors()

        sensors = data["sensors"]

        data.update({

            "temperatures":
                self.filter_sensors(
                    sensors,
                    "Temperature"
                ),

            "fans":
                self.filter_sensors(
                    sensors,
                    "Fan"
                ),

            "voltages":
                self.filter_sensors(
                    sensors,
                    "Voltage"
                ),

            "power":
                self.filter_sensors(
                    sensors,
                    "Power"
                ),

            "clocks":
                self.filter_sensors(
                    sensors,
                    "Clock"
                ),

            "loads":
                self.filter_sensors(
                    sensors,
                    "Load"
                ),

            "controls":
                self.filter_sensors(
                    sensors,
                    "Control"
                ),

            "all_sensors": sensors
        })

        return data


    # ==========================================
    # RESET STATISTICS
    # ==========================================

    def reset_statistics(self):

        self.statistics.clear()


    # ==========================================
    # RESOURCE CLEANUP
    # ==========================================

    def close(self):

        if self.computer is not None:

            try:

                self.computer.Close()

            except Exception as error:

                self.errors.append({
                    "source": "LHM Cleanup",
                    "error": str(error)
                })

            finally:

                self.computer = None
                self.lhm_available = False

        if self.nvml_available:

            try:

                self.nvml.nvmlShutdown()

            except Exception as error:

                self.errors.append({
                    "source": "NVML Cleanup",
                    "error": str(error)
                })

            finally:

                self.nvml_available = False
                self.nvml = None

        self.initialized = False
