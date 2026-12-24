"""Synthetic tests for Phase 11, including real SQLite integration."""
import tempfile
import time
import unittest
from pathlib import Path
from core.external_device_monitor import ExternalDeviceAnalyzer,ExternalDeviceMonitor
from core.external_device_history import device_history
from core.storage_engine import StorageEngine, summary
from core.monitoring_engine import MonitoringEngine
from test_engine_unit import payloads, FakeProvider

STAMP="2026-12-20T00:00:00+00:00"


def disk(n=2,uid="unique-a",**kw):
    d=dict(number=n,name="Synthetic USB",unique_id=uid,serial="",bus="USB",size=16*1024**3,
           health="Healthy",operational=["Online"],is_read_only=False,is_offline=False,
           partition_style="MBR",volumes=[dict(letter="E",filesystem="exFAT",health="Healthy",
                                                size=1000,free=500,partition_number=1)],
           volume_error=None,reliability=None,reliability_error=None,reliability_attempted=False)
    d.update(kw)
    return d


def raw(rows,io=None):
    return {"disks":rows,"io":io or {},"io_error":None}


def counters(n=2,b=0,c=0,t=0):
    return {f"physicaldrive{n}":dict(read_bytes=b,write_bytes=b,read_count=c,write_count=c,
                                     read_time=t,write_time=t)}


class Tests(unittest.TestCase):
    def setUp(self):
        self.a=ExternalDeviceAnalyzer()

    def analyze(self,rows,io=None,mono=1):
        return self.a.analyze(raw(rows,io),mono,STAMP)

    def test_usb_only(self):
        data,_=self.analyze([disk(),disk(0,"internal",bus="SATA")])
        self.assertEqual(data["total_devices"],1)

    def test_empty_valid_scan(self):
        data,events=self.analyze([])
        self.assertEqual(data["total_devices"],0)
        self.assertEqual(events,[])

    def test_initial_presence_not_connection(self):
        _,events=self.analyze([disk()])
        self.assertEqual(events[0][0],"external_present_at_start")

    def test_insert_remove_once(self):
        self.analyze([])
        _,e=self.analyze([disk()])
        self.assertEqual(e[0][0],"external_connected")
        self.assertEqual(self.analyze([disk()])[1],[])
        self.assertEqual(self.analyze([])[1][0][0],"external_removed")
        self.assertEqual(self.analyze([])[1],[])

    def test_no_false_unplug_on_failure(self):
        self.analyze([disk()])
        self.a.failed_scan()
        _,e=self.analyze([disk()])
        self.assertEqual(e,[])

    def test_removal_after_gap_labeled(self):
        self.analyze([disk()])
        self.a.failed_scan()
        _,e=self.analyze([])
        self.assertTrue(e[0][1]["after_scan_gap"])

    def test_no_rates_first_sample(self):
        d,_=self.analyze([disk()],counters())
        self.assertIsNone(d["devices"][0]["performance"]["read_mib_s"])

    def test_rate_and_latency(self):
        self.analyze([disk()],counters(),mono=1)
        d,_=self.analyze([disk()],counters(b=10*1024**2,c=20,t=100),mono=3)
        p=d["devices"][0]["performance"]
        self.assertEqual((p["read_mib_s"],p["read_iops"],p["read_ms_per_op"]),(5,10,5))

    def test_zero_activity_valid(self):
        self.analyze([disk()],counters(),mono=1)
        d,_=self.analyze([disk()],counters(),mono=2)
        p=d["devices"][0]["performance"]
        self.assertEqual(p["read_mib_s"],0)
        self.assertIsNone(p["read_ms_per_op"])

    def test_reset_invalid(self):
        self.analyze([disk()],counters(b=100),mono=1)
        d,_=self.analyze([disk()],counters(b=0),mono=2)
        self.assertIsNone(d["devices"][0]["performance"]["read_mib_s"])

    def test_disk_reuse_no_cross_device_rates(self):
        self.analyze([disk()],counters(),mono=1)
        d,e=self.analyze([disk(uid="different")],counters(b=500),mono=2)
        self.assertIsNone(d["devices"][0]["performance"]["read_mib_s"])
        self.assertEqual({k for k,_ in e},{"external_connected","external_removed"})

    def test_drive_number_change_resets_rate(self):
        a,_=self.analyze([disk()],counters(),mono=1)
        b,_=self.analyze([disk(n=3)],counters(n=3,b=500),mono=2)
        self.assertEqual(a["devices"][0]["device_id"],b["devices"][0]["device_id"])
        self.assertIsNone(b["devices"][0]["performance"]["read_mib_s"])

    def test_no_guessed_letter_mapping(self):
        d,_=self.analyze([disk()],{"e:":counters()["physicaldrive2"]})
        self.assertEqual(d["devices"][0]["performance_status"],"UNAVAILABLE")

    def test_duplicate_reported_ids_session_local(self):
        d,_=self.analyze([disk(),disk(3)])
        self.assertEqual(len({r["device_id"] for r in d["devices"]}),2)
        self.assertTrue(all(r["identity_quality"]=="session_local" for r in d["devices"]))

    def test_missing_identity_not_stable_across_sessions(self):
        d,_=self.analyze([disk(uid="0000")])
        b,_=ExternalDeviceAnalyzer().analyze(raw([disk(uid="0000")]),1,STAMP)
        self.assertNotEqual(d["devices"][0]["device_id"],b["devices"][0]["device_id"])

    def test_weak_id_does_not_rejoin_after_removal(self):
        a,_=self.analyze([disk(uid="")])
        self.analyze([])
        b,_=self.analyze([disk(uid="")])
        self.assertNotEqual(a["devices"][0]["device_id"],b["devices"][0]["device_id"])

    def test_no_raw_ids_in_results(self):
        d,_=self.analyze([disk(uid="secret-id",serial="ser-123")])
        self.assertNotIn("secret-id",str(d))
        self.assertNotIn("ser-123",str(d))

    def test_healthy_not_verified_health(self):
        d,_=self.analyze([disk()])
        self.assertEqual(d["devices"][0]["health_assessment"],"INSUFFICIENT_EVIDENCE")

    def test_warning_recommendation(self):
        d,_=self.analyze([disk(health="Warning")])
        self.assertEqual(d["devices"][0]["health_assessment"],"WARNING_REPORTED")

    def test_uncorrected_error_increase(self):
        self.analyze([disk(reliability={"read_errors_uncorrected":1})])
        d,e=self.analyze([disk(reliability={"read_errors_uncorrected":3})],mono=2)
        self.assertEqual(e[0][0],"external_error_counter_increase")
        self.assertEqual(e[0][1]["delta"]["read_errors_uncorrected"],2)

    def test_unknown_and_invalid_reliability_values(self):
        d,_=self.analyze([disk(reliability={"temperature":0,"wear":255,"read_errors_total":-1})])
        self.assertTrue(all(v is None for v in d["devices"][0]["reliability"].values()))

    def test_duplicate_disk_number_rejected(self):
        with self.assertRaises(ValueError):
            self.analyze([disk(),disk(uid="different")])

    def test_ambiguous_volume_capacity(self):
        d,_=self.analyze([disk(volumes=[dict(size=10,free=11)])])
        self.assertIsNone(d["devices"][0]["volumes"][0]["used_percent"])

    def test_background_and_sqlite_compatibility(self):
        factories={n:(lambda n=n,m=m:FakeProvider(m,payloads()[n])) for n,(_,_,m) in MonitoringEngine.PROVIDERS.items()}
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"history.db"
            with MonitoringEngine(factories=factories) as engine:
                with StorageEngine(db,engine.monitoring_mode,engine.is_admin,sample_interval=.01) as store:
                    with ExternalDeviceMonitor(interval=.01,scanner=lambda _:raw([disk()],counters())) as ext:
                        end=time.monotonic()+3
                        while time.monotonic()<end:
                            snapshot=ext.enrich(engine.poll())
                            store.submit(snapshot)
                            if snapshot["providers"]["external_devices"]["fresh"]:
                                self.assertEqual(sum(snapshot["provider_counts"].values()),8)
                                break
                            time.sleep(.02)
                        else:
                            self.fail("Worker did not complete")
            h=device_history(db)
            self.assertEqual(summary(db)["integrity"],"ok")
            self.assertEqual(h["devices"][0]["sample_count"],1)
            self.assertEqual(h["events"][0]["kind"],"external_present_at_start")
            self.assertEqual(device_history(db,device_id="unmatched")["devices"],[])
            self.assertEqual(len(device_history(db,include_records=True)["records"]),1)

    def test_previous_phase10_history_preserved(self):
        factories={n:(lambda n=n,m=m:FakeProvider(m,payloads()[n])) for n,(_,_,m) in MonitoringEngine.PROVIDERS.items()}
        with tempfile.TemporaryDirectory() as tmp:
            db=Path(tmp)/"history.db"
            with MonitoringEngine(factories=factories) as engine:
                with StorageEngine(db,engine.monitoring_mode,engine.is_admin) as store:
                    store.submit(engine.poll())
            before=summary(db)
            self.assertEqual(device_history(db)["devices"],[])
            with MonitoringEngine(factories=factories) as engine:
                with StorageEngine(db,engine.monitoring_mode,engine.is_admin) as store:
                    with ExternalDeviceMonitor(interval=.01,scanner=lambda _:raw([disk()])) as ext:
                        end=time.monotonic()+3
                        while time.monotonic()<end:
                            snap=ext.enrich(engine.poll())
                            store.submit(snap)
                            if snap["providers"]["external_devices"]["fresh"]:
                                break
                            time.sleep(.02)
                        else:
                            self.fail("USB scan did not complete")
            after=summary(db)
            self.assertEqual(after["sessions"],before["sessions"]+1)
            self.assertGreaterEqual(after["samples"],before["samples"]+8)
            self.assertEqual(after["integrity"],"ok")

    def test_background_failure_does_not_break_existing_snapshot(self):
        def fail(_):
            raise PermissionError("synthetic denial")
        with ExternalDeviceMonitor(interval=.01,scanner=fail) as ext:
            end=time.monotonic()+3
            while time.monotonic()<end:
                p,events=ext.poll()
                if p["attempted"]:
                    self.assertEqual(p["status"],"ERROR")
                    self.assertFalse(p["fresh"])
                    self.assertEqual(events,{})
                    break
                time.sleep(.02)
            else:
                self.fail("Worker did not report failure")


if __name__=="__main__":
    unittest.main(verbosity=2)
