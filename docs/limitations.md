# Limitations

- Some sensors need administrator rights or are not exposed by the hardware.
- GPU readings use NVIDIA NVML; other GPUs may show only partial data.
- SMART needs `smartctl`; some USB bridges and RAID controllers block it.
- The GUI does not record monitoring history or collect new Windows events. It reads what the
  existing tools already stored, so the events and incidents shown can be out of date.
- Charts cover the current session only (last 120 readings).
- External-device performance history is not shown; Hardware lists USB devices only.
- Incidents are grouped by time and process identity. Correlation is not causation.
- Health thresholds are application defaults, not manufacturer limits.
