
import unittest

from core.event_log_analyzer import normalize


def make_event(data):
    fields = "".join(
        f'<Data Name="{name}">{value}</Data>'
        for name, value in data.items()
    )
    return f"""<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">
      <System>
        <Provider Name="Application Error"/>
        <EventID>1000</EventID>
        <Level>2</Level>
        <TimeCreated SystemTime="2026-12-17T15:54:14.0446999Z"/>
        <EventRecordID>109151</EventRecordID>
        <Channel>Application</Channel>
      </System>
      <EventData>{fields}</EventData>
    </Event>"""


class CrashEvidenceTests(unittest.TestCase):

    def test_extracts_application_error_metadata(self):
        xml = make_event({
            "AppName": "Cloudflare WARP.exe",
            "AppVersion": "2026.6.850.0",
            "ModuleName": "flutter_windows.dll",
            "ModuleVersion": "0.0.0.0",
            "ExceptionCode": "0xc0000005",
            "FaultingOffset": "0x000000000001df20",
            "ProcessId": "0x347C",
            "ProcessCreationTime": "0x1DD8E3EA6272DBC",
        })

        result = normalize(xml, "Application")
        evidence = result["evidence"]

        self.assertEqual(evidence["application_name"], "Cloudflare WARP.exe")
        self.assertEqual(evidence["faulting_module"], "flutter_windows.dll")
        self.assertEqual(evidence["exception_code"], "0xC0000005")
        self.assertEqual(evidence["fault_offset"], "0x000000000001df20")
        self.assertEqual(evidence["process_id"], "0x347C")
        self.assertIn("process_creation_time", evidence)

    def test_rejects_paths_and_malformed_metadata(self):
        xml = make_event({
            "AppName": r"C:\\Program Files\\example.exe",
            "ModuleName": "module.dll",
            "ExceptionCode": "not-a-code",
            "ProcessId": "invalid",
        })

        evidence = normalize(xml, "Application")["evidence"]

        self.assertNotIn("application_name", evidence)
        self.assertNotIn("exception_code", evidence)
        self.assertNotIn("process_id", evidence)
        self.assertEqual(evidence["faulting_module"], "module.dll")

    def test_does_not_store_unapproved_fields(self):
        xml = make_event({
            "AppName": "example.exe",
            "ApplicationPath": r"C:\\Private\\example.exe",
            "UserId": "12345",
            "ReportId": "private-report-id",
        })

        evidence = normalize(xml, "Application")["evidence"]

        self.assertEqual(set(evidence), {"application_name"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
