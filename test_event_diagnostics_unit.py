"""Phase 12.1 offline tests. Uses the existing Phase 12 synthetic fixtures."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from core.event_diagnostics import (CI, CIP, FW, SCM, UPDATE, assess, enhance,
                                    inspect_local, local_fields, save_report)
from core.event_log_analyzer import normalize, describe
from core.event_log_store import scan
from core.windows_event_reader import LogReadError
from test_event_logs import main
from test_event_logs_unit import Fake, NOW, xml


def sample(provider, eid, channel="System", fields=None, rid=1):
    # Keep the Phase 12 privacy sentinel, but not as a second FileName.
    raw=xml(rid,provider,eid,channel).replace('Name="FileName">private-file', 'Name="PrivateTestField">private-file')
    extras="".join(f'<Data Name="{k}">{v}</Data>' for k,v in (fields or {}).items())
    raw=raw.replace("</EventData>",extras+"</EventData>")
    return describe(normalize(raw, channel)),raw


class Tests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory=Path(tmp.name)
        self.db=self.directory/"windows_events.db"

    def test_auto_collision(self):
        now=datetime(2026,12,20,22,15,30)
        a=save_report({"n":1},self.directory,True,now)
        b=save_report({"n":2},self.directory,True,now)
        self.assertEqual(a.name,"windows_event_report_20261220_221530.json")
        self.assertEqual(b.name,"windows_event_report_20261220_221530_01.json")
        self.assertEqual(json.loads(a.read_text())["n"],1)

    def test_explicit_preserved(self):
        dest=self.directory/"existing.json"
        dest.write_text("untouched")
        with self.assertRaises(FileExistsError):
            save_report({},dest)
        self.assertEqual(dest.read_text(),"untouched")

    def test_cli_export_twice(self):
        scan(Fake(),self.db,now=NOW)
        with redirect_stdout(io.StringIO()):
            for _ in range(2):
                self.assertEqual(main(["--history","--db",str(self.db),"--grouped","--export"]),0)
        self.assertEqual(len(list(self.directory.glob("*.json"))),2)

    def test_scoped_rules(self):
        for provider,eid,channel,cat in [
            (UPDATE,20,"System","windows_update"),(FW,2042,"System","firewall"),
            (SCM,7000,"System","service"),(SCM,7009,"System","service"),
            ("PostgreSQL",0,"Application","database")]:
            self.assertEqual(assess(sample(provider,eid,channel)[0])["category"],cat)
            self.assertEqual(assess(sample("Other",eid,channel)[0])["category"],"other")

    def test_dcom_context_only_warning(self):
        row=sample("Microsoft-Windows-DistributedCOM",10016)[0]
        self.assertEqual(assess(row)["review_priority"],"CONTEXT")
        self.assertEqual(assess(dict(row,level=2))["review_priority"],"REVIEW")

    def test_grouping_preserves_rows_and_orders(self):
        rows=[sample(CIP,3033,CI,rid=i)[0] for i in range(1,48)]
        rows.append(sample("Microsoft-Windows-Kernel-Power",41)[0])
        result=enhance({"records":rows})
        self.assertEqual(len(result["records"]),48)
        self.assertEqual([g["record_count"] for g in result["diagnostic_groups"]],[1,47])
        self.assertNotIn("review_priority",rows[0])

    def test_distinct_levels_separate(self):
        row=sample(SCM,7000)[0]
        result=enhance({"records":[row,dict(row,level=2,level_name="Error")]})
        self.assertEqual(len(result["diagnostic_groups"]),2)
        self.assertEqual(result["recurring_in_result"][0]["category"],"service")

    def test_ci_basename_only(self):
        row,raw=sample(CIP,3033,CI,{"ProcessNameBuffer":r"\Device\Users\secret\brave.exe",
                                     "FileNameBuffer":r"C:\Program Files\Windhawk\windhawk.dll"})
        self.assertEqual(local_fields(row,raw),{"process":"brave.exe","component":"windhawk.dll"})
        self.assertNotIn("brave.exe",json.dumps(row))

    def test_conflicting_component_names_not_guessed(self):
        row,raw=sample(CIP,3033,CI,{"FileName":"one.dll","FileNameBuffer":"different.dll"})
        self.assertNotIn("component",local_fields(row,raw))

    def test_no_reused_record_identity(self):
        row,raw=sample(CIP,3033,CI,{"FileName":"another.dll"})
        self.assertFalse(local_fields(dict(row,record_id=2),raw))
        self.assertFalse(local_fields(dict(row,source_time="wrong"),raw))
        self.assertFalse(local_fields(row,None))

    def test_reject_command_and_freeform(self):
        row,raw=sample(CIP,3033,CI,{"ProcessName":"tool.exe --debug","FileName":"x.dll:ads"})
        self.assertEqual(local_fields(row,raw),{})

    def test_application_details(self):
        row,raw=sample("Application Error",1000,"Application",{
            "AppName":"example.exe","ModuleName":"mod.dll","ExceptionCode":"c0000005"})
        self.assertEqual(local_fields(row,raw),{"application":"example.exe","module":"mod.dll",
                                                "exception_code":"0xC0000005"})

    def test_service_params(self):
        for eid,key in [(7000,"param1"),(7009,"param2")]:
            row,raw=sample(SCM,eid,fields={key:"Example Service"})
            self.assertEqual(local_fields(row,raw),{"service":"Example Service"})

    def test_update_details(self):
        row,raw=sample(UPDATE,20,fields={"errorCode":"0x80070002","updateTitle":"Test update KB1234567"})
        self.assertEqual(local_fields(row,raw),{"update_error":"0x80070002","update":"KB1234567"})

    def test_graceful_access_failure(self):
        reader=Mock()
        reader.lookup.side_effect=LogReadError("test",5)
        self.assertEqual(inspect_local(reader,[sample(CIP,3033,CI)[0]])[0][-1],{})

    def test_history_details_not_exported(self):
        row,raw=sample(CIP,3033,CI,{"ProcessName":"brave.exe","FileName":"windhawk.dll"})
        f=Fake(0)
        f.data[CI]={1:raw}
        scan(f,self.db,channels=[CI],now=NOW)
        out=io.StringIO()
        with patch("test_event_logs.WindowsEventReader",return_value=f),redirect_stdout(out):
            self.assertEqual(main(["--history","--db",str(self.db),"--details","--export"]),0)
        self.assertIn("windhawk.dll",out.getvalue())
        report=next(self.directory.glob("*.json")).read_text(encoding="utf-8")
        self.assertNotIn("windhawk.dll",report)
        self.assertNotIn("brave.exe",report)
        self.assertNotIn(b"windhawk.dll",self.db.read_bytes())


if __name__=="__main__":
    unittest.main(verbosity=2)
