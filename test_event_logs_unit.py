"""Phase 12 offline verification. Synthetic XML only; real temporary SQLite files."""
import ctypes as ct
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import Mock
from core.windows_event_reader import WindowsEventReader, LogReadError
from core.event_log_analyzer import normalize, classify, describe
from core.event_log_store import scan, history, usb_context
from core.storage_engine import StorageEngine, summary
from test_event_logs import main

SYSTEM="System"
APP="Application"
POWER="Microsoft-Windows-Kernel-Power"
STAMP="2026-01-01T00:00:00.1234567Z"
NOW=1767225601


def xml(rid=1,p="disk",eid=157,ch=SYSTEM,stamp=STAMP,code=0):
    return f"""<Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">
    <System><Provider Name="{p}"/><EventID Qualifiers="0">{eid}</EventID>
    <Level>3</Level><TimeCreated SystemTime="{stamp}"/>
    <EventRecordID>{rid}</EventRecordID><Channel>{ch}</Channel>
    <Computer>private-pc</Computer><Security UserID="S-PRIVATE"/></System>
    <EventData><Data Name="BugcheckCode">{code}</Data>
    <Data Name="FileName">private-file</Data></EventData></Event>"""


class Fake:
    def __init__(self,n=3):
        self.data={SYSTEM:{i:xml(i) for i in range(1,n+1)},APP:{}}
        self.fail={}

    def lookup(self,channel,rid):
        return self.data[channel].get(rid)

    def page(self,channel,after,limit):
        if channel in self.fail:
            raise LogReadError("test",self.fail[channel])
        rows=self.data[channel]
        return [rows[i] for i in sorted(rows,reverse=after is None)
                if after is None or i>after][:limit]


class Tests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db=Path(temp.name)/"win.db"
        self.monitor=self.db.with_name("monitoring.db")
        self.reader=Fake()

    def sync(self,limit=200,now=NOW):
        return scan(self.reader,self.db,limit=limit,now=now)

    def test_privacy(self):
        r=json.dumps(describe(normalize(xml(),SYSTEM)))
        for s in ("private-pc","S-PRIVATE","private-file","EventData"):
            self.assertNotIn(s,r)

    def test_provider_sensitive(self):
        self.assertEqual(classify(SYSTEM,"DISK",157)["category"],"disk_removal")
        self.assertEqual(classify(SYSTEM,"Other",157)["category"],"other")
        self.assertEqual(classify(APP,"disk",157)["category"],"other")

    def test_1001_not_always_bugcheck(self):
        self.assertEqual(classify(APP,"Windows Error Reporting",1001)["category"],"report")
        self.assertEqual(classify(SYSTEM,"Microsoft-Windows-WER-SystemErrorReporting",1001)["category"],"bugcheck")

    def test_bugcheck_conversion(self):
        self.assertEqual(normalize(xml(1,POWER,41,code=159),SYSTEM)["evidence"],
                         {"reported_bugcheck_code":"0x0000009F"})
        self.assertEqual(normalize(xml(1,POWER,41),SYSTEM)["evidence"],{})
        self.assertEqual(normalize(xml(code=159),SYSTEM)["evidence"],{})

    def test_precise_time(self):
        row=normalize(xml(),SYSTEM)
        self.assertEqual(row["source_time"],STAMP)
        self.assertEqual(describe(row)["timestamp_utc"],"2026-01-01T00:00:00.123456+00:00")
        self.assertEqual(normalize(xml(stamp="2026-01-01T06:00:00+06:00"),SYSTEM)["occurred_at"],NOW-1)

    def test_malformed_and_unsafe_xml(self):
        for s in ("<bad>","<Event/>","<!DOCTYPE X>"+xml(),xml(0),xml(stamp="bad")):
            with self.assertRaises(ValueError):
                normalize(s,SYSTEM)

    def test_channel_mismatch(self):
        with self.assertRaises(ValueError):
            normalize(xml(),APP)

    def test_preview_no_writes(self):
        result=scan(self.reader)
        self.assertEqual(len(result["records"]),3)
        self.assertFalse(self.db.exists())

    def test_initial_recent_tail(self):
        r=self.sync(2)["channels"][0]
        self.assertTrue(r["older_history_omitted"])
        self.assertEqual([x["record_id"] for x in history(self.db)["records"]],[3,2])

    def test_idempotent(self):
        self.sync()
        self.assertEqual(self.sync()["channels"][0]["inserted"],0)
        self.assertEqual(history(self.db)["stored_total"],3)

    def test_incremental_catchup(self):
        self.sync()
        self.reader=Fake(8)
        for want in (True,True,False):
            self.assertEqual(self.sync(2)["channels"][0]["more_pending"],want)
        self.assertEqual(history(self.db)["stored_total"],8)

    def test_gap_reset_and_dedup(self):
        self.sync()
        del self.reader.data[SYSTEM][3]
        self.reader.data[SYSTEM][4]=xml(4)
        r=self.sync()["channels"][0]
        self.assertTrue(r["cursor_reset"])
        self.assertEqual((r["duplicates"],r["inserted"]),(2,1))
        self.assertEqual(history(self.db)["stored_total"],4)

    def test_record_number_reused(self):
        self.sync()
        self.reader.data[SYSTEM][3]=xml(3,stamp="2026-01-01T01:00:00Z")
        self.assertTrue(self.sync()["channels"][0]["cursor_reset"])
        self.assertEqual(history(self.db)["stored_total"],4)

    def test_empty_log_reset(self):
        self.sync()
        self.reader=Fake(0)
        self.assertTrue(self.sync()["channels"][0]["cursor_reset"])
        self.assertFalse(self.sync()["channels"][0]["cursor_reset"])
        self.assertEqual(history(self.db)["stored_total"],3)

    def test_denied_channel_isolated(self):
        self.reader.fail[APP]=5
        r=self.sync()
        self.assertEqual(r["channels"][1]["status"],"ACCESS_DENIED")
        self.assertEqual(r["channels"][0]["inserted"],3)

    def test_failure_preserves_cursor(self):
        self.sync()
        self.reader=Fake(4)
        self.reader.fail[SYSTEM]=15011
        self.assertEqual(self.sync()["channels"][0]["status"],"STALE_QUERY")
        self.reader.fail.clear()
        self.assertEqual(self.sync()["channels"][0]["inserted"],1)

    def test_bad_page_retries(self):
        self.sync()
        self.reader=Fake(5)
        self.reader.data[SYSTEM][5]="broken"
        self.assertEqual(self.sync()["channels"][0]["status"],"INVALID_PAGE")
        self.assertEqual(history(self.db)["stored_total"],3)
        self.reader.data[SYSTEM][5]=xml(5)
        self.assertEqual(self.sync()["channels"][0]["inserted"],2)

    def test_atomic_insert_and_bookmark(self):
        self.sync()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("""CREATE TRIGGER refuse BEFORE INSERT ON win_events WHEN NEW.record_id=5
                BEGIN SELECT RAISE(ABORT,'test'); END""")
        self.reader=Fake(5)
        with self.assertRaises(sqlite3.IntegrityError):
            self.sync()
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT record_id FROM bookmarks").fetchone()[0],3)
        self.assertEqual(history(self.db)["stored_total"],3)

    def test_retention(self):
        self.sync()
        self.sync(now=NOW+91*86400)
        self.assertEqual(history(self.db)["stored_total"],0)

    def test_recurrence_limited_to_exact_source_and_result(self):
        self.reader.data[SYSTEM][4]=xml(4,"other")
        self.sync()
        groups=history(self.db)["recurring_in_result"]
        self.assertEqual(len(groups),1)
        self.assertEqual(groups[0]["count"],3)
        self.assertEqual(history(self.db,limit=2)["recurring_in_result"],[])

    def test_channel_history_filters(self):
        self.reader.data[APP][2]=xml(2,"Application Error",1000,APP)
        self.sync()
        result=history(self.db,channel=APP,provider="application error",event_id=1000)
        self.assertEqual(len(result["records"]),1)
        self.assertEqual(result["integrity"],"ok")
        self.assertEqual(result["stored_total"],4)

    def test_invalid_arguments(self):
        for limit in (0,1001,2.5,True):
            with self.assertRaises(ValueError):
                self.sync(limit)
        with self.assertRaises(ValueError):
            scan(self.reader,channels=["Security"])

    def test_monitor_db_rejected_unchanged(self):
        with StorageEngine(self.monitor,"STANDARD",False):
            pass
        before=summary(self.monitor)
        with self.assertRaises(ValueError):
            scan(self.reader,self.monitor)
        self.assertEqual(before,summary(self.monitor))

    def test_optional_usb_window(self):
        with StorageEngine(self.monitor,"STANDARD",False) as store:
            sid=store.session_id
        with closing(sqlite3.connect(self.monitor)) as db:
            with db:
                for seconds,kind in [(0,"external_removed"),(121,"external_connected"),(1,"started_pids")]:
                    db.execute("""INSERT INTO events(session_id,sequence,occurred_at,kind,detail)
                        VALUES(?,1,?,?,?)""",(sid,NOW+seconds,kind,'["private-name"]'))
        self.sync()
        before=summary(self.monitor)
        result=usb_context(history(self.db),self.monitor)
        self.assertNotIn("private-name",json.dumps(result))
        nearby=result["records"][0]["nearby_usb_observations"]
        self.assertEqual([h["kind"] for h in nearby],["external_removed"])
        self.assertEqual(before,summary(self.monitor))

    def test_missing_usb_database_not_created(self):
        with self.assertRaises(sqlite3.OperationalError):
            usb_context({"records":[]},self.monitor)
        self.assertFalse(self.monitor.exists())

    def test_json_export_and_no_overwrite(self):
        self.sync()
        f=self.db.with_suffix(".json")
        args=["--history","--db",str(self.db),"--export",str(f)]
        with redirect_stdout(io.StringIO()),redirect_stderr(io.StringIO()):
            self.assertEqual(main(args),0)
            before=f.read_bytes()
            with self.assertRaises(SystemExit):
                main(args)
        self.assertEqual(before,f.read_bytes())
        self.assertEqual(len(json.loads(before)["records"]),3)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.reader=WindowsEventReader.__new__(WindowsEventReader)
        self.reader.query=Mock(return_value=1)
        self.closed=[]
        self.reader.close=self.closed.append
        self.reader.last_error=lambda:259

    @staticmethod
    def one(handle,size,events,timeout,flags,returned):
        events[0]=2
        returned._obj.value=1
        return True

    def test_forward_reverse_query(self):
        self.reader.next=Mock(return_value=False)
        self.reader.page(SYSTEM,None,3)
        self.assertEqual(self.reader.query.call_args.args[-1],0x201)
        self.reader.page(SYSTEM,42,3)
        self.assertEqual(self.reader.query.call_args.args[-1],0x101)
        self.assertIn("EventRecordID > 42",self.reader.query.call_args.args[2])
        self.assertEqual(self.closed,[1,1])

    def test_native_permission_error(self):
        self.reader.query.return_value=None
        self.reader.last_error=lambda:5
        with self.assertRaisesRegex(LogReadError,"ACCESS_DENIED"):
            self.reader.page(SYSTEM,None,1)

    def test_failed_render_closes_handles(self):
        self.reader.next=self.one
        self.reader.render=Mock(return_value=False)
        self.reader.last_error=lambda:5
        with self.assertRaises(LogReadError):
            self.reader.lookup(SYSTEM,1)
        self.assertEqual(self.closed,[2,1])

    def test_two_pass_render(self):
        self.reader.next=self.one
        self.reader.last_error=lambda:122
        def render(ctx,evt,flag,size,buf,used,count):
            used._obj.value=(len(xml())+1)*ct.sizeof(ct.c_wchar)
            if size==0:
                return False
            buf.value=xml()
            return True
        self.reader.render=render
        self.assertEqual(self.reader.lookup(SYSTEM,1),xml())
        self.assertEqual(self.closed,[2,1])

    def test_timeout_not_empty(self):
        self.reader.next=Mock(return_value=False)
        self.reader.last_error=lambda:1460
        with self.assertRaisesRegex(LogReadError,"TIMEOUT"):
            self.reader.page(APP,None,2)
        self.assertEqual(self.closed,[1])


if __name__=="__main__":
    unittest.main(verbosity=2)
