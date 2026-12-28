# User guide

## Install and start (PowerShell, from the project root)
    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    python -m pip install -r requirements.txt
    python main.py

Run PowerShell as administrator for readings such as CPU temperature.

## Pages
- **Overview:** key readings, history, subsystem status, recent Windows events.
- **Monitoring:** history, provider status, all sensors.
- **Hardware:** processor, graphics, board, memory, BIOS, OS, USB devices.
- **Storage:** drives; select one for SMART attributes and findings.
- **Reliability:** incidents from stored events; select one for its timeline.
- **Health:** status, coverage, findings and limitations.
- **Reports:** health, incident (select it on Reliability first) and diagnostic exports.
- **Settings:** refresh interval.

Diagnostic exports contain hardware identifiers and your PC name. Review them before sharing.
