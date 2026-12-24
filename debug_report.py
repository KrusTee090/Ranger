
import sys
import ctypes
import time
from pathlib import Path

library_path = (
    Path(__file__).resolve().parent
    / "libs"
    / "LibreHardwareMonitor"
)

sys.path.append(str(library_path))

import clr

clr.AddReference(
    str(library_path / "LibreHardwareMonitorLib.dll")
)

from LibreHardwareMonitor.Hardware import Computer  # pyright: ignore[reportMissingImports]

print(
    "Administrator:",
    bool(ctypes.windll.shell32.IsUserAnAdmin())
)

computer = Computer()

computer.IsCpuEnabled = True
computer.IsMotherboardEnabled = True
computer.IsGpuEnabled = True


def update_hardware(hardware):

    hardware.Update()

    for subhardware in hardware.SubHardware:
        update_hardware(subhardware)


try:

    computer.Open()

    for _ in range(3):

        for hardware in computer.Hardware:
            update_hardware(hardware)

        time.sleep(1)

    report = computer.GetReport()

    report_path = (
        Path(__file__).resolve().parent
        / "hardware_debug_report.txt"
    )

    report_path.write_text(
        str(report),
        encoding="utf-8"
    )

    print("Diagnostic report generated.")
    print("Saved to:", report_path)

except Exception as error:

    print(type(error).__name__)
    print(str(error))

finally:

    computer.Close()
