"""Phase 10: asynchronous, local SQLite history for Phase 09 snapshots."""
import csv
import json
import math
import queue
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

DAY = 86400
SCHEMA = """
CREATE TABLE sessions (
 id TEXT PRIMARY KEY, started_at REAL NOT NULL, ended_at REAL,
 mode TEXT NOT NULL, administrator INTEGER NOT NULL, engine_version TEXT NOT NULL,
 end_reason TEXT
);
CREATE TABLE samples (
 session_id TEXT NOT NULL REFERENCES sessions(id), sequence INTEGER NOT NULL,
 provider TEXT NOT NULL, collected_at REAL NOT NULL, status TEXT NOT NULL,
 payload TEXT NOT NULL, PRIMARY KEY(session_id,sequence,provider)
);
CREATE INDEX samples_provider_time ON samples(provider,collected_at);
CREATE INDEX samples_time ON samples(collected_at);
CREATE TABLE metrics (
 session_id TEXT NOT NULL, sequence INTEGER NOT NULL,
 provider TEXT NOT NULL, name TEXT NOT NULL, collected_at REAL NOT NULL,
 value REAL NOT NULL, unit TEXT NOT NULL,
 PRIMARY KEY(session_id,sequence,name),
 FOREIGN KEY(session_id,sequence,provider) REFERENCES samples(session_id,sequence,provider)
 ON DELETE CASCADE
);
CREATE INDEX metrics_name_time ON metrics(name,collected_at);
CREATE TABLE events (
 id INTEGER PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id),
 sequence INTEGER NOT NULL, occurred_at REAL NOT NULL, kind TEXT NOT NULL,
 detail TEXT NOT NULL
);
CREATE INDEX events_kind_time ON events(kind,occurred_at);
CREATE INDEX events_time ON events(occurred_at);
CREATE TABLE hourly (
 session_id TEXT NOT NULL REFERENCES sessions(id), hour_start INTEGER NOT NULL,
 name TEXT NOT NULL, unit TEXT NOT NULL, count INTEGER NOT NULL,
 total REAL NOT NULL, minimum REAL NOT NULL, maximum REAL NOT NULL,
 PRIMARY KEY(session_id,hour_start,name,unit)
);
CREATE INDEX hourly_name_time ON hourly(name,hour_start);
CREATE INDEX hourly_time ON hourly(hour_start);
PRAGMA user_version=1;
"""


def epoch(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Timestamp must include timezone.")
    return dt.timestamp()


def iso(value):
    return datetime.fromtimestamp(value, timezone.utc).isoformat()


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def connect(path, readonly=False):
    path = Path(path).resolve()
    conn = sqlite3.connect(path.as_uri() + "?mode=ro" if readonly else str(path),
                           uri=readonly, timeout=10)
    conn.execute("PRAGMA busy_timeout=10000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def prune(conn, now, retention):
    raw, events, aggregate = retention
    conn.execute("DELETE FROM samples WHERE collected_at < ?", (now - raw*DAY,))
    conn.execute("DELETE FROM events WHERE occurred_at < ?", (now - events*DAY,))
    conn.execute("DELETE FROM hourly WHERE hour_start < ?", (now - aggregate*DAY,))
    conn.execute("""DELETE FROM sessions WHERE started_at < ?
        AND id NOT IN (SELECT session_id FROM samples UNION SELECT session_id FROM events
                       UNION SELECT session_id FROM hourly)
        AND ended_at IS NOT NULL""", (now - max(retention)*DAY,))


def initialize(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone():
            raise RuntimeError("Refusing to initialize an unrelated database.")
        conn.executescript("BEGIN IMMEDIATE;\n" + SCHEMA + "\nCOMMIT;")
    elif version != 1:
        raise RuntimeError(f"Unsupported database schema version: {version}")
    if conn.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower() != "wal":
        raise RuntimeError("WAL mode could not be enabled.")
    conn.execute("PRAGMA synchronous=FULL")


class StorageEngine:
    """One producer thread, one dedicated SQLite writer; separate read connections.

    submit() acknowledges queue acceptance, not durability. close() drains the
    queue and commits session completion. Writer errors and a full queue raise
    visibly; neither silently discards history.
    """
    def __init__(self, path, mode, administrator, engine_version="1.0",
                 sample_interval=5, queue_size=256, batch_size=32,
                 retention=(30, 90, 365), clock=None):
        if (isinstance(sample_interval, bool) or not math.isfinite(sample_interval)
                or sample_interval <= 0):
            raise ValueError("Invalid sample interval.")
        if any(type(n) is not int or n <= 0 for n in (queue_size, batch_size)):
            raise ValueError("Invalid queue or batch size.")
        if len(retention) != 3 or any(type(n) is not int or n <= 0 for n in retention):
            raise ValueError("Retention must contain three positive day counts.")
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.session_id = uuid.uuid4().hex
        self._session = (self.session_id, time.time(), mode, int(bool(administrator)),
                         engine_version)
        self._mode, self._admin = mode, bool(administrator)
        self._interval = sample_interval
        self._clock = clock or time.monotonic
        self._queue = queue.Queue(queue_size)
        self._batch = batch_size
        self._retention = tuple(retention)
        self._last = {}
        self._states = {}
        self._sequence = 0
        self._owner = threading.get_ident()
        self._ready = threading.Event()
        self._error = None
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="sqlite-history-writer")
        self._thread.start()
        self._ready.wait()
        self._check_error()

    def _check_error(self):
        if self._error is not None:
            raise RuntimeError(f"SQLite writer failed: {self._error}") from self._error

    def _check_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("Use one producer thread for submit and close.")

    def submit(self, snapshot):
        self._check_owner()
        self._check_error()
        if self._closed:
            raise RuntimeError("StorageEngine is closed.")
        if snapshot["schema_version"] != 1:
            raise ValueError("Unsupported monitoring snapshot.")
        if (snapshot["monitoring_mode"] != self._mode
                or snapshot["administrator"] != self._admin):
            raise ValueError("Snapshot does not match session mode.")
        seq = snapshot["sequence"]
        if type(seq) is not int or seq <= self._sequence:
            raise ValueError("Snapshot sequence must increase within the session.")
        stamp = epoch(snapshot["timestamp"])
        now = self._clock()
        samples, metrics, events = [], [], []
        last, states = self._last.copy(), self._states.copy()
        sid = self.session_id
        selected = {}
        def event(kind, detail):
            events.append((sid, seq, stamp, kind, encode(detail)))

        for name, p in snapshot["providers"].items():
            status = p["status"]
            state = (status, p.get("error"))
            if p["attempted"] and states.get(name) != state:
                event("provider_status", {"provider": name, "previous": states.get(name),
                                          "status": status, "error": p.get("error")})
                states[name] = state
            if (p["fresh"] and not p["stale"] and status in ("OK", "DEGRADED")
                    and p["data"] is not None
                    and (name not in last or now-last[name] >= self._interval
                         or self._states.get(name) != state)):
                collected = epoch(p["collected_at"])
                samples.append((sid, seq, name, collected, status, encode(p["data"])))
                selected[name] = p["collected_at"]
                last[name] = now
        for name, entry in snapshot["overview"].items():
            if not isinstance(entry, dict):
                continue
            source, value = entry.get("source"), entry.get("value")
            if (source in selected and entry.get("collected_at") == selected[source]
                    and type(value) in (int, float) and math.isfinite(value)):
                metrics.append((sid, seq, source, name, epoch(selected[source]),
                                value, entry["unit"]))
        # These are fresh-only event lists from Phase 09, independent of logging cadence.
        for key in ("process_events", "device_events"):
            for kind, items in (snapshot.get(key) or {}).items():
                if items:
                    event(kind, items)
        if samples or events:
            try:
                self._queue.put_nowait((samples, metrics, events))
            except queue.Full:
                self._check_error()
                raise RuntimeError("History queue full; snapshot was not accepted.")
        self._last, self._states, self._sequence = last, states, seq
        self._check_error()
        return {"samples": len(samples), "metrics": len(metrics), "events": len(events)}

    def _write(self, conn, bundle):
        samples, metrics, events = bundle
        conn.executemany("INSERT INTO samples VALUES (?,?,?,?,?,?)", samples)
        conn.executemany("INSERT INTO metrics VALUES (?,?,?,?,?,?,?)", metrics)
        conn.executemany("""INSERT INTO events(session_id,sequence,occurred_at,kind,detail)
                           VALUES (?,?,?,?,?)""", events)
        for sid, _, _, name, ts, value, unit in metrics:
            conn.execute("""INSERT INTO hourly VALUES (?,?,?,?,1,?,?,?)
                ON CONFLICT(session_id,hour_start,name,unit) DO UPDATE SET
                count=count+1,total=total+excluded.total,
                minimum=min(minimum,excluded.minimum),maximum=max(maximum,excluded.maximum)
                """, (sid, int(ts//3600)*3600, name, unit, value, value, value))

    def _run(self):
        conn = None
        try:
            conn = connect(self.path)
            initialize(conn)
            with conn:
                conn.execute("""INSERT INTO sessions(id,started_at,mode,administrator,engine_version)
                                VALUES (?,?,?,?,?)""", self._session)
                prune(conn, time.time(), self._retention)
            self._ready.set()
            next_prune = time.monotonic()+3600
            while True:
                item = self._queue.get()
                batch = [item]
                if item[0] != "STOP":
                    for _ in range(self._batch-1):
                        try:
                            item = self._queue.get_nowait()
                        except queue.Empty:
                            break
                        batch.append(item)
                        if item[0] == "STOP":
                            break
                with conn:
                    for item in batch:
                        if item[0] == "STOP":
                            conn.execute("UPDATE sessions SET ended_at=?,end_reason=? WHERE id=?",
                                         (time.time(), item[1], self.session_id))
                        else:
                            self._write(conn, item)
                    if time.monotonic() >= next_prune:
                        prune(conn, time.time(), self._retention)
                        next_prune = time.monotonic()+3600
                if batch[-1][0] == "STOP":
                    break
        except Exception as exc:
            self._error = exc
        finally:
            if conn is not None:
                conn.close()
            self._ready.set()

    def close(self, reason="normal"):
        self._check_owner()
        if not self._closed:
            self._closed = True
            while self._thread.is_alive() and self._error is None:
                try:
                    self._queue.put(("STOP", str(reason)), timeout=.2)
                    break
                except queue.Full:
                    continue
            self._thread.join()
        self._check_error()

    def __enter__(self):
        return self

    def __exit__(self, typ, exc, tb):
        self.close("normal" if typ is None else typ.__name__)


def summary(path):
    conn = connect(path, readonly=True)
    try:
        result = {table: conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                  for table in ("sessions", "samples", "metrics", "events", "hourly")}
        result["unfinished_sessions"] = conn.execute(
            "SELECT COUNT(*) FROM sessions WHERE ended_at IS NULL").fetchone()[0]
        result["providers"] = dict(conn.execute("SELECT provider,COUNT(*) FROM samples GROUP BY provider"))
        result["integrity"] = conn.execute("PRAGMA quick_check").fetchone()[0]
        return result
    finally:
        conn.close()


def export_metrics(path, destination, fmt="csv", metric=None, start=None, end=None,
                   hourly=False):
    """Stream numeric history to CSV or JSON; time bounds are UTC epoch seconds."""
    if fmt not in ("csv", "json"):
        raise ValueError("Format must be csv or json.")
    path, destination = Path(path).resolve(), Path(destination).resolve()
    if destination in (path, Path(str(path)+"-wal"), Path(str(path)+"-shm"),
                       Path(str(path)+"-journal")):
        raise ValueError("Destination cannot be the database or its sidecar files.")
    conn = connect(path, readonly=True)
    conn.row_factory = sqlite3.Row
    try:
        t = "hour_start" if hourly else "collected_at"
        cols = ("session_id,hour_start AS timestamp,name,unit,count,total/count AS average,"
                "minimum,maximum" if hourly else
                "session_id,collected_at AS timestamp,name,unit,value,provider")
        sql = f"SELECT {cols} FROM {'hourly' if hourly else 'metrics'} WHERE 1=1"
        params = []
        for condition, value in (("name=?", metric), (f"{t}>=?", start), (f"{t}<?", end)):
            if value is not None:
                sql += " AND " + condition
                params.append(value)
        cursor = conn.execute(sql + f" ORDER BY {t},name", params)
        count = 0
        # Exclusive creation prevents accidental overwriting of source files/exports.
        with destination.open("x", encoding="utf-8", newline="") as output:
            if fmt == "csv":
                writer = csv.DictWriter(output, fieldnames=[d[0] for d in cursor.description])
                writer.writeheader()
            else:
                output.write("[")
            for row in cursor:
                item = dict(row)
                item["timestamp"] = iso(item["timestamp"])
                if fmt == "csv":
                    writer.writerow(item)
                else:
                    output.write(("," if count else "") + "\n" + encode(item))
                count += 1
            if fmt == "json":
                output.write("\n]\n")
        return count
    finally:
        conn.close()
