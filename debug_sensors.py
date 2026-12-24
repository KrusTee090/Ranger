
import sys
import time
import ctypes
from pathlib import Path

import clr


# Locate LibreHardwareMonitor
library_path = (
    Path(__file__).resolve().parent
    / "libs"
    / "LibreHardwareMonitor"
)

sys.path.append(str(library_path))

clr.AddReference(
    str(library_path / "LibreHardwareMonitorLib.dll")
)

from LibreHardwareMonitor.Hardware import Computer  # pyright: ignore[reportMissingImports]


# Check process permissions
print("=" * 80)
print("LIBREHARDWAREMONITOR SENSOR DEBUGGER")
print("=" * 80)

print(
    "Administrator:",
    bool(ctypes.windll.shell32.IsUserAnAdmin())
)

computer = Computer()

computer.IsCpuEnabled = True
computer.IsGpuEnabled = True
computer.IsMotherboardEnabled = True
computer.IsMemoryEnabled = True
computer.IsStorageEnabled = True
computer.IsControllerEnabled = True


def inspect_hardware(hardware, depth=0):

    indent = "    " * depth

    hardware.Update()

    print(f"\n{indent}Hardware: {hardware.Name}")
    print(f"{indent}Type: {hardware.HardwareType}")
    print(f"{indent}ID: {hardware.Identifier}")

    for sensor in hardware.Sensors:

        print(
            f"{indent}  "
            f"[{sensor.SensorType}] "
            f"{sensor.Name}: "
            f"{sensor.Value}"
        )

    for subhardware in hardware.SubHardware:

        inspect_hardware(
            subhardware,
            depth + 1
        )


try:

    computer.Open()

    # Allow sensors to initialize
    for cycle in range(3):

        print("\n" + "=" * 80)
        print(f"SENSOR SCAN {cycle + 1}")
        print("=" * 80)

        for hardware in computer.Hardware:

            inspect_hardware(hardware)

        time.sleep(2)

except Exception as error:

    print("\nERROR:", type(error).__name__)
    print(str(error))

finally:

    computer.Close()

    print("\nDebugging completed.")
