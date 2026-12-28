# Architecture and data flow

    core/ providers -> MonitoringEngine.poll()          (worker thread)
                    -> normalize -> evaluate -> report
    SQLite stores   -> crash_analyzer.analyze()         (read-only)
                    -> gui/services.py                  (plain display values)
                    -> Qt signals -> gui/pages.py       (GUI thread)

| Module | Role |
|---|---|
| main_window.py | Navigation, signals, exports, status bar |
| worker.py | Creates, polls and closes the engine on one thread |
| services.py | Adapts backend results; no widgets |
| pages.py, components.py, theme.py | Presentation only |

## Worker lifecycle
The engine is thread-affine, so it lives entirely inside `MonitorWorker.run()`. Closing the window
requests interruption and waits for the current poll to finish. A slow SMART query can delay this.

## Refresh
Poll interval is 1-60 s (default 3). Processes and sensors are collected at most every 3 s, hardware
every 60 s, SMART every 300 s. Events reload about every 60 s; crash analysis every 300 s.

## Data contracts (`services.build_view`)
| Key | Content | Missing value |
|---|---|---|
| cards | (value, note, status) x4 | "Unavailable" |
| history | percent or °C per metric | None, drawn as a gap |
| health | (subsystem, status) | "Not evaluated" |
| providers | (name, state) | "Waiting"; "Stale" when old |
| sensors | (name, device, value+unit, status) | "Unavailable" |
| inventory | section -> (item, property, value) | "Not reported" or empty |
| drives | (row, attributes, findings) | "Unavailable" |
| health_details | coverage, findings, limitations | empty |

Times are shown in local time. Exports are UTF-8 JSON.

## Databases
`windows_events.db` and `monitoring.db` are looked for in `data/`, then the project root (next to
the executable in a packaged build). The GUI only reads them.
