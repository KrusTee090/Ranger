# Validation report (27 December 2026)

Environment: Linux container, offscreen Qt. **Not Windows.**

| Check | Result |
|---|---|
| Backend unittest modules (17 files), run one by one | 231 passed, matching the recorded baseline |
| GUI and service tests (`test_gui.py`) | 6 passed |
| Live run: all pages, 3 export types, repeat export refused, shutdown | passed |
| Every page at 1000x650, 1280x800, 1920x1080 (layout build) | no horizontal overflow |

The other `test_*.py` files are manual hardware scripts and were not run.

## Still to verify on Windows
- [ ] Sensors, CPU temperature, GPU, SMART and hardware inventory show real values
- [ ] Maximize, restore, minimum size; keyboard focus visible
- [ ] Close during a drive scan
- [ ] Unreadable or locked database shows a message
- [ ] Database integrity scripts (`validate_*.py`)
- [ ] Packaged build on a PC without Python

## Licences to review before distributing
| Component | Note |
|---|---|
| smartmontools | GPL v2: include COPYING and offer source |
| LibreHardwareMonitor and bundled DLLs | Check each licence file; LibreHardwareMonitor is MPL 2.0 |
| PySide6 | LGPL v3 or commercial |
| psutil, pythonnet, nvidia-ml-py, WMI, pywin32 | Check the installed package metadata |
