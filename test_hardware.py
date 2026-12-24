
from core.hardware_monitor import HardwareMonitor
import json
import time


print("=" * 70)
print("WINDOWS HARDWARE INFORMATION ENGINE V1.0")
print("=" * 70)

print("\nInitializing hardware monitor...")

start_time = time.monotonic()

try:

    monitor = HardwareMonitor()

    print("Collecting hardware information...\n")

    hardware = monitor.get_all_hardware()

    print(json.dumps(
        hardware,
        indent=4,
        ensure_ascii=False
    ))

    elapsed = time.monotonic() - start_time

    print("\n" + "=" * 70)

    print(
        f"Collection completed in {elapsed:.2f} seconds."
    )

    print(
        f"Query errors: {len(hardware['errors'])}"
    )

    print("=" * 70)

except Exception as error:

    print("\nHardware monitoring failed:")
    print(type(error).__name__, str(error))
