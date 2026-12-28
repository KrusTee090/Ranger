import json
from pathlib import Path

analysis_path = Path("data/phase_13_2_4_validation.json")
diagnostic_path = Path("data/phase_13_2_3_INC-0001_diagnostic.json")

analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
diagnostic = json.loads(diagnostic_path.read_text(encoding="utf-8"))

incident_id = diagnostic["incident_overview"]["incident_id"]

matches = [
    item for item in analysis["incidents"]
    if item.get("incident_id") == incident_id
]

errors = []

if len(matches) != 1:
    errors.append("Incident ID is missing or duplicated")
else:
    source = matches[0]

    if diagnostic["incident_overview"]["title"] != source.get("title"):
        errors.append("Incident title mismatch")

    if diagnostic["confirmed_evidence"]["records"] != [
        dict(event, evidence_role="primary")
        for event in source.get("windows_events", [])
        if event.get("category") not in {
            "eventlog_context", "planned_shutdown_context"
        }
    ]:
        errors.append("Primary evidence mismatch")

    if diagnostic["timeline"] != source.get("timeline"):
        errors.append("Timeline mismatch")

assessment = diagnostic["diagnostic_assessment"]["assessment"]

if assessment.get("root_cause", {}).get("status") != "not_established":
    errors.append("Root-cause status incorrect")

if diagnostic["evidence_gaps"].get("coverage") != "partial":
    errors.append("Evidence coverage mismatch")

if diagnostic["recommendations"].get("classification") != "suggestions":
    errors.append("Recommendations classification incorrect")

print("Diagnostic incident:", incident_id)
print("Primary evidence records:", diagnostic["confirmed_evidence"]["windows_event_count"])
print("Timeline entries:", len(diagnostic["timeline"]))
print("Root cause:", assessment.get("root_cause", {}).get("status"))
print("Evidence coverage:", diagnostic["evidence_gaps"].get("coverage"))
print("Errors:", errors)
print("DIAGNOSTIC INTEGRITY:", "PASS" if not errors else "FAIL")
