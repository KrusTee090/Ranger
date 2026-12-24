
import pynvml


class GPUMonitor:

    def __init__(self):
        self.available = False
        self.error = None

        try:
            pynvml.nvmlInit()
            self.available = True

        except pynvml.NVMLError as error:
            self.error = str(error)

    @staticmethod
    def to_gb(value):
        return round(value / (1024 ** 3), 2)

    @staticmethod
    def safe_read(function, *args):
        try:
            return function(*args)
        except pynvml.NVMLError:
            return None

    @staticmethod
    def decode_text(value):
        if isinstance(value, bytes):
            return value.decode("utf-8", errors="replace")
        return value

    def get_gpu_info(self):

        if not self.available:
            return []

        gpu_list = []

        gpu_count = pynvml.nvmlDeviceGetCount()

        for index in range(gpu_count):

            handle = pynvml.nvmlDeviceGetHandleByIndex(index)

            name = self.safe_read(
                pynvml.nvmlDeviceGetName, handle
            )

            utilization = self.safe_read(
                pynvml.nvmlDeviceGetUtilizationRates, handle
            )

            memory = self.safe_read(
                pynvml.nvmlDeviceGetMemoryInfo, handle
            )

            temperature = self.safe_read(
                pynvml.nvmlDeviceGetTemperature,
                handle,
                pynvml.NVML_TEMPERATURE_GPU
            )

            power = self.safe_read(
                pynvml.nvmlDeviceGetPowerUsage, handle
            )

            power_limit = self.safe_read(
                pynvml.nvmlDeviceGetPowerManagementLimit,
                handle
            )

            core_clock = self.safe_read(
                pynvml.nvmlDeviceGetClockInfo,
                handle,
                pynvml.NVML_CLOCK_GRAPHICS
            )

            memory_clock = self.safe_read(
                pynvml.nvmlDeviceGetClockInfo,
                handle,
                pynvml.NVML_CLOCK_MEM
            )

            fan_speed = self.safe_read(
                pynvml.nvmlDeviceGetFanSpeed, handle
            )

            driver = self.safe_read(
                pynvml.nvmlSystemGetDriverVersion
            )

            gpu_data = {
                "index": index,
                "name": self.decode_text(name),
                "driver_version": self.decode_text(driver),

                "usage_percent": (
                    utilization.gpu if utilization else None
                ),

                "temperature_c": temperature,

                "vram_total_gb": (
                    self.to_gb(memory.total) if memory else None
                ),

                "vram_used_gb": (
                    self.to_gb(memory.used) if memory else None
                ),

                "vram_free_gb": (
                    self.to_gb(memory.free) if memory else None
                ),

                "vram_usage_percent": (
                    round(memory.used / memory.total * 100, 2)
                    if memory and memory.total else None
                ),

                "power_watts": (
                    round(power / 1000, 2)
                    if power is not None else None
                ),

                "power_limit_watts": (
                    round(power_limit / 1000, 2)
                    if power_limit is not None else None
                ),

                "core_clock_mhz": core_clock,
                "memory_clock_mhz": memory_clock,
                "fan_speed_percent": fan_speed
            }

            gpu_list.append(gpu_data)

        return gpu_list

    def close(self):
        if self.available:
            try:
                pynvml.nvmlShutdown()
            finally:
                self.available = False
