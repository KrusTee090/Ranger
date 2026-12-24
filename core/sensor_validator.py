import math


class SensorValidator:

    VALID = "VALID"
    INVALID = "INVALID"
    SUSPICIOUS = "SUSPICIOUS"
    UNAVAILABLE = "UNAVAILABLE"

    @staticmethod
    def result(status, reason=None):

        return {
            "status": status,
            "reason": reason,
            "usable": status == SensorValidator.VALID
        }

    @classmethod
    def validate(
        cls,
        sensor_type,
        value,
        hardware_type=None,
        sensor_name="",
        cpu_usage=None
    ):

        # Missing sensor value
        if value is None:
            return cls.result(
                cls.UNAVAILABLE,
                "Sensor reading is unavailable."
            )

        # Convert reading to a numeric value
        try:
            value = float(value)

        except (ValueError, TypeError, OverflowError):
            return cls.result(
                cls.INVALID,
                "Sensor reading is not numeric."
            )

        # Reject NaN and infinity
        if not math.isfinite(value):
            return cls.result(
                cls.INVALID,
                "Sensor reading is not finite."
            )

        sensor_type = str(sensor_type).lower()
        hardware_type = str(hardware_type).lower()
        sensor_name = str(sensor_name).lower()

        is_cpu = hardware_type == "cpu"

        cpu_active = (
            cpu_usage is not None
            and cpu_usage >= 10
        )

        # Temperature validation
        if sensor_type == "temperature":

            if value < -273.15:
                return cls.result(
                    cls.INVALID,
                    "Temperature is physically impossible."
                )

            if is_cpu and value == 0:
                return cls.result(
                    cls.SUSPICIOUS,
                    "CPU temperature returned zero."
                )

            if value > 150:
                return cls.result(
                    cls.SUSPICIOUS,
                    "Unusually high hardware temperature."
                )

        # Percentage validation
        elif sensor_type in (
            "load",
            "control",
            "level"
        ):

            if not 0 <= value <= 100:
                return cls.result(
                    cls.INVALID,
                    "Percentage is outside 0-100."
                )

        # Fan speed validation
        elif sensor_type == "fan":

            if value < 0:
                return cls.result(
                    cls.INVALID,
                    "Fan speed cannot be negative."
                )

            # Zero RPM can be legitimate.

        # Clock validation
        elif sensor_type == "clock":

            if value < 0:
                return cls.result(
                    cls.INVALID,
                    "Clock speed cannot be negative."
                )

            if (
                is_cpu
                and value == 0
                and "average" in sensor_name
                and ("effective" not in sensor_name or cpu_active)
            ):
                return cls.result(
                    cls.SUSPICIOUS,
                    "CPU average clock is zero or effective clock is zero under load."
                )

        # Power validation
        elif sensor_type == "power":

            if (
                is_cpu
                and value == 0
                and "package" in sensor_name
            ):
                return cls.result(
                    cls.SUSPICIOUS,
                    "CPU package power returned zero."
                )

        # Storage and throughput validation
        elif sensor_type in (
            "data",
            "smalldata",
            "throughput"
        ):

            if value < 0:
                return cls.result(
                    cls.INVALID,
                    "Reading cannot be negative."
                )

        return cls.result(cls.VALID)
