"""Conservative SMART interpretation. No predictions or drive modifications."""


def integer(value):
    # smartctl JSON numbers are normally integers.
    if isinstance(value, dict):
        value = value.get("value")
    return value if type(value) is int and value >= 0 else None


class StorageAnalyzer:
    VERSION = "1.0"

    @staticmethod
    def analyze(drive):
        findings = []

        def add(code, level, detail, action):
            findings.append(dict(code=code, severity=level, message=detail,
                                 recommendation=action))

        backup = "Back up important files promptly and review the drive with its manufacturer diagnostics."
        if drive["smart_passed"] is False:
            add("smart_failed", "CRITICAL", "Drive reports a failing SMART status.", backup)

        status = drive["exit_status"]
        if status is not None:
            if status & 8:
                add("smart_status_bit", "CRITICAL", "smartctl reports a failing health status.", backup)
            if drive["protocol"] == "ATA":
                if status & 16:
                    add("ata_threshold", "CRITICAL", "A current ATA prefail threshold was reached.", backup)
                if status & 32:
                    add("ata_past_threshold", "WARNING", "ATA attribute crossed a threshold in the past.", backup)
                if status & 64:
                    add("ata_error_history", "INFO", "ATA error log contains historical entries.", "Review the error log and monitor changes.")
                if status & 128:
                    add("ata_test_history", "WARNING", "ATA self-test log contains errors.", backup)

        m = drive["metrics"]
        for field, code, label in (
            ("reallocated_sectors", "reallocated", "Reallocated sector count"),
            ("pending_sectors", "pending", "Pending sector count"),
            ("uncorrectable_sectors", "uncorrectable", "Offline uncorrectable sector count"),
        ):
            if m.get(field) is not None and m[field] > 0:
                add(code, "WARNING", f"{label} is {m[field]}.", backup)

        if (m.get("interface_crc_errors") or 0) > 0:
            add("crc_errors", "INFO", "Historical interface CRC errors are reported.",
                "Monitor for increases; inspect SATA data cable and connectors if errors recur.")

        if (m.get("nvme_critical_warning") or 0) > 0:
            add("nvme_critical", "CRITICAL", f"NVMe critical warning mask: 0x{m['nvme_critical_warning']:02x}.", backup)
        spare, threshold = m.get("available_spare_percent"), m.get("spare_threshold_percent")
        if spare is not None and threshold is not None and spare < threshold:
            add("nvme_spare", "CRITICAL", "Available spare is below the drive's reported threshold.", backup)
        if m.get("percentage_used") is not None and m["percentage_used"] >= 100:
            add("nvme_endurance", "WARNING", "Reported NVMe endurance consumption is at least 100%.",
                "Maintain current backups and plan replacement; this does not predict a failure date.")
        if (m.get("media_errors") or 0) > 0:
            add("nvme_media_errors", "WARNING", "NVMe media/data integrity errors have been recorded.", backup)
        if (m.get("unsafe_shutdowns") or 0) > 0:
            add("unsafe_shutdowns", "INFO", "NVMe reports past unsafe shutdowns.",
                "Correlate with Windows shutdown history; the count alone does not indicate drive failure.")

        if drive["collection_status"] != "COMPLETE":
            add("incomplete", "INFO", "SMART collection was incomplete or unavailable.",
                "Check drive support, hardware connection and permissions; retry if appropriate.")

        levels = {f["severity"] for f in findings}
        if "CRITICAL" in levels:
            health = "CRITICAL"
        elif "WARNING" in levels:
            health = "WARNING"
        elif drive["collection_status"] != "COMPLETE" or not (
            drive["smart_passed"] is True or m.get("nvme_critical_warning") == 0
        ):
            health = "UNKNOWN"
        else:
            health = "NO_ALERTS_REPORTED"

        return {"health_status": health, "findings": findings}
