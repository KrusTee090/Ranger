
from core.system_monitor import SystemMonitor
import json
import time

monitor = SystemMonitor()

# Allow time for CPU measurement
time.sleep(1)

data = monitor.get_all_metrics()

print(json.dumps(data, indent=4))
