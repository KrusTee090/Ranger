
from core.gpu_monitor import GPUMonitor
import json

monitor = GPUMonitor()

try:
    if monitor.available:
        data = monitor.get_gpu_info()
        print(json.dumps(data, indent=4))
    else:
        print("GPU monitoring unavailable:", monitor.error)

finally:
    monitor.close()
