"""Synthetic integration tests (no real hardware required)."""
import csv
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock
from core.monitoring_engine import MonitoringEngine
from core.storage_engine import StorageEngine, summary, export_metrics, connect, prune, DAY
from test_engine_unit import Clock, FakeProvider, payloads


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name)/"monitoring.db"
        self.clock = Clock()
        self.sources = {n: FakeProvider(m, payloads()[n])
                        for n, (_, _, m) in MonitoringEngine.PROVIDERS.items()}
        self.engine = MonitoringEngine(clock=self.clock,
                      factories={n: Mock(return_value=obj) for n,obj in self.sources.items()})
        self.addCleanup(self.engine.close)

    def logger(self, **kw):
        logger = StorageEngine(self.db, self.engine.monitoring_mode, self.engine.is_admin,
                               clock=self.clock, **kw)
        self.addCleanup(logger.close)
        return logger

    def poll(self, logger, advance=0):
        self.clock.advance(advance)
        return logger.submit(self.engine.poll())

    def sql(self, sql, params=()):
        c = connect(self.db, readonly=True)
        try:
            return c.execute(sql, params).fetchall()
        finally:
            c.close()

    def test_baseline_all_seven(self):
        with self.logger() as log:
            self.assertEqual(self.poll(log)["samples"], 7)
        self.assertEqual(summary(self.db)["providers"], {n:1 for n in self.sources})

    def test_only_fresh_and_cadence(self):
        with self.logger() as log:
            self.poll(log)
            self.assertEqual(self.poll(log,1)["samples"],0)
            self.assertEqual(self.poll(log,5)["samples"],5)
        self.assertEqual(summary(self.db)["providers"]["storage"],1)
        self.assertEqual(summary(self.db)["providers"]["hardware"],1)

    def test_stale_failed_sample_not_saved(self):
        with self.logger() as log:
            self.poll(log)
            self.sources["system"].collect.side_effect = RuntimeError("simulated")
            self.poll(log,6)
        self.assertEqual(summary(self.db)["providers"]["system"],1)
        self.assertEqual(len(self.sql("SELECT * FROM events WHERE detail LIKE '%simulated%'")),1)

    def test_unavailable_not_logged_as_valid(self):
        self.sources["gpu"].collect.return_value = []
        with self.logger() as log:
            self.poll(log)
        self.assertNotIn("gpu",summary(self.db)["providers"])

    def test_degraded_provider_is_preserved(self):
        self.sources["storage"].collect.return_value["drives"][0]["collection_status"]="PARTIAL"
        with self.logger() as log:
            self.poll(log)
        self.assertEqual(self.sql("SELECT status FROM samples WHERE provider='storage'"),[("DEGRADED",)])

    def test_lifecycle_events_independent_of_cadence(self):
        with self.logger() as log:
            self.poll(log)
            self.sources["processes"].collect.return_value["started_pids"]=[99]
            self.assertEqual(self.poll(log,1)["samples"],0)
            self.poll(log) # cached events must not repeat
        self.assertEqual(self.sql("SELECT detail FROM events WHERE kind='started_pids'"),
                         [("[12]",),("[99]",)])

    def test_duplicate_sequence_rejected(self):
        with self.logger() as log:
            snapshot=self.engine.poll()
            log.submit(snapshot)
            with self.assertRaises(ValueError):
                log.submit(snapshot)

    def test_zero_and_null_handling(self):
        self.sources["system"].collect.return_value["cpu"]["usage_percent"]=None
        with self.logger() as log:
            self.poll(log)
        self.assertEqual(self.sql("SELECT value FROM metrics WHERE name='disk_write_mib_s'"),[(0.0,)])
        self.assertEqual(self.sql("SELECT value FROM metrics WHERE name='cpu_usage_percent'"),[])

    def test_rollup_count_total_min_max(self):
        with self.logger() as log:
            self.poll(log)
            self.sources["system"].collect.return_value["cpu"]["usage_percent"]=60
            self.poll(log,6)
        self.assertEqual(self.sql("SELECT sum(count),sum(total),min(minimum),max(maximum) FROM hourly WHERE name='cpu_usage_percent'"),
                         [(2,80.0,20.0,60.0)])

    def test_close_commits_session_and_drains_queue(self):
        log=self.logger(sample_interval=.1)
        for _ in range(15):
            self.poll(log,1)
        log.close()
        self.assertEqual(summary(self.db)["unfinished_sessions"],0)
        self.assertEqual(summary(self.db)["providers"]["system"],15)

    def test_sessions_separate(self):
        with self.logger() as a:
            self.poll(a)
        with self.logger() as b:
            self.poll(b,6)
        self.assertNotEqual(a.session_id,b.session_id)
        self.assertEqual(summary(self.db)["sessions"],2)

    def test_exports(self):
        with self.logger() as log:
            self.poll(log)
        csvfile=self.db.with_suffix(".csv")
        jsonfile=self.db.with_suffix(".json")
        self.assertEqual(export_metrics(self.db,csvfile,"csv","cpu_usage_percent"),1)
        with csvfile.open() as f:
            self.assertEqual(float(next(csv.DictReader(f))["value"]),20)
        self.assertEqual(export_metrics(self.db,jsonfile,"json","cpu_usage_percent",hourly=True),1)
        self.assertEqual(json.loads(jsonfile.read_text())[0]["average"],20)

    def test_export_no_overwrite(self):
        with self.logger() as log:
            self.poll(log)
        with self.assertRaises(ValueError):
            export_metrics(self.db,self.db,"json")
        existing=self.db.with_suffix(".csv")
        existing.write_text("preserve")
        with self.assertRaises(FileExistsError):
            export_metrics(self.db,existing)
        self.assertEqual(existing.read_text(),"preserve")

    def test_retention_cascade_keeps_rollups(self):
        with self.logger() as log:
            self.poll(log)
        c=connect(self.db)
        try:
            with c:
                prune(c,time.time()+31*DAY,(30,90,365))
        finally:
            c.close()
        s=summary(self.db)
        self.assertEqual(s["samples"],0)
        self.assertEqual(s["metrics"],0)
        self.assertGreater(s["hourly"],0)
        self.assertGreater(s["events"],0)

    def test_integrity_and_wal(self):
        with self.logger() as log:
            self.poll(log)
        self.assertEqual(summary(self.db)["integrity"],"ok")
        self.assertEqual(self.sql("PRAGMA journal_mode"),[("wal",)])
        self.assertEqual(self.sql("PRAGMA foreign_key_check"),[])

    def test_invalid_schema_refused(self):
        c=sqlite3.connect(self.db)
        c.execute("PRAGMA user_version=99")
        c.close()
        with self.assertRaises(RuntimeError):
            self.logger()

    def test_concurrent_read_while_writer_open(self):
        with self.logger() as log:
            self.poll(log)
            self.assertEqual(summary(self.db)["sessions"],1)
            self.poll(log,6)
        self.assertEqual(summary(self.db)["providers"]["system"],2)

    def test_writer_failure_reported(self):
        log=self.logger()
        c=connect(self.db)
        try:
            with c:
                c.execute("CREATE TRIGGER reject_sample BEFORE INSERT ON samples BEGIN SELECT RAISE(ABORT,'test writer failure'); END")
        finally:
            c.close()
        try:
            self.poll(log)
        except RuntimeError:
            pass
        with self.assertRaisesRegex(RuntimeError,"test writer failure"):
            log.close()
        # Expected failure: suppress registered cleanup raising the same error.
        self._cleanups.pop()
        self.assertEqual(summary(self.db)["unfinished_sessions"],1)


if __name__=="__main__":
    unittest.main(verbosity=2)
