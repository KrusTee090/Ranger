
from core.rate_monitor import RateMonitor
import time
import json

monitor = RateMonitor()

print("Rate Monitoring Engine started.")
print("Press Ctrl+C to stop.")

try:

    while True:

        time.sleep(1)

        data = monitor.get_rates()

        print("\n" + "=" * 60)
        print(json.dumps(data, indent=4))

except KeyboardInterrupt:

    print("\nRate monitoring stopped.")
