"""Independent SQLite history for Windows records, plus read-only Phase 11 context."""
import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from datetime import datetime, timezone
from core.windows_event_reader import CHANNELS, DEFAULT_CHANNELS, LogReadError
from core.event_log_analyzer import normalize, describe, recurring

APP_ID = 0x50484D45
SCHEMA = f"""
BEGIN IMMEDIATE;
CREATE TABLE win_events(
 channel TEXT NOT NULL, record_id INTEGER NOT NULL, provider TEXT NOT NULL,
 event_id INTEGER NOT NULL, source_time TEXT NOT NULL, level INTEGER NOT NULL,
 occurred_at REAL NOT NULL, evidence TEXT NOT NULL,
 PRIMARY KEY(channel,record_id,source_time,provider,event_id));
CREATE INDEX win_time ON win_events(occurred_at DESC);
CREATE INDEX win_source ON win_events(channel,provider,event_id,occurred_at DESC);
CREATE TABLE bookmarks(channel TEXT PRIMARY KEY, record_id INTEGER NOT NULL,
 source_time TEXT NOT NULL, provider TEXT NOT NULL, event_id INTEGER NOT NULL);
PRAGMA application_id={APP_ID};
PRAGMA user_version=1;
COMMIT;
"""
KEY = ("record_id","source_time","provider","event_id")
DAY = 86400


def _open(path, read_only=False):
    path=Path(path).resolve()
    if not read_only:
        path.parent.mkdir(parents=True, exist_ok=True)
    mode="ro" if read_only else "rwc"
    db=sqlite3.connect(path.as_uri()+"?mode="+mode, uri=True,timeout=5)
    try:
        db.row_factory=sqlite3.Row
        app=db.execute("PRAGMA application_id").fetchone()[0]
        version=db.execute("PRAGMA user_version").fetchone()[0]
        if not read_only and not app and not version and not db.execute(
                "SELECT 1 FROM sqlite_master LIMIT 1").fetchone():
            db.executescript(SCHEMA)
        elif app != APP_ID or version!=1:
            raise ValueError("Not a supported Phase 12 database. Use a separate windows_events.db.")
        if not read_only:
            if db.execute("PRAGMA journal_mode=WAL").fetchone()[0].lower()!="wal":
                raise RuntimeError("SQLite WAL unavailable.")
            db.execute("PRAGMA synchronous=FULL")
        return db
    except BaseException:
        db.close()
        raise


def _key(item):
    return tuple(item[k] for k in KEY) if item is not None else None


def _bookmark(db,channel):
    return db.execute("SELECT * FROM bookmarks WHERE channel=?",(channel,)).fetchone()


def _page(reader,channel,cursor,limit):
    reset=False
    if cursor is not None:
        raw=reader.lookup(channel,cursor["record_id"])
        if raw is None or _key(normalize(raw,channel)) != _key(cursor):
            reset=True
    after=cursor["record_id"] if cursor is not None and not reset else None
    raw=reader.page(channel,after,limit+1)
    limited=len(raw)>limit
    rows=[normalize(xml,channel) for xml in raw[:limit]]
    if after is None:
        rows.reverse()
    prev=after or 0
    for item in rows:
        if item["record_id"]<=prev:
            raise ValueError("Unexpected event order. Page rejected.")
        prev=item["record_id"]
    info={"channel":channel,"status":"OK","read":len(rows),"cursor_reset":reset,
          "mode":"incremental" if after is not None else "recent_tail",
          "older_history_omitted":limited and after is None,
          "more_pending":limited and after is not None}
    return rows,info


def _save(db,channel,rows,prior,info,cutoff):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if _key(_bookmark(db,channel))!=_key(prior):
            raise RuntimeError("Bookmark changed; run a single importer and retry.")
        if info["cursor_reset"]:
            db.execute("DELETE FROM bookmarks WHERE channel=?",(channel,))
        saved=old=0
        for item in rows:
            if item["occurred_at"]<cutoff:
                old+=1
                continue
            params=dict(item,evidence=json.dumps(item["evidence"],allow_nan=False))
            saved+=db.execute("""INSERT INTO win_events
                (channel,record_id,provider,event_id,source_time,level,occurred_at,evidence)
                VALUES (:channel,:record_id,:provider,:event_id,:source_time,:level,:occurred_at,:evidence)
                ON CONFLICT(channel,record_id,source_time,provider,event_id) DO NOTHING""",params).rowcount
        if rows:
            db.execute("""INSERT OR REPLACE INTO bookmarks
                (channel,record_id,source_time,provider,event_id)
                VALUES (:channel,:record_id,:source_time,:provider,:event_id)""",rows[-1])
        pruned=db.execute("DELETE FROM win_events WHERE channel=? AND occurred_at<?",
                          (channel,cutoff)).rowcount
    info.update(inserted=saved,duplicates=len(rows)-old-saved,expired=old,pruned=pruned)


def scan(reader,path=None,channels=DEFAULT_CHANNELS,limit=200,now=None):
    """Preview if path is None. Commit each channel and its cursor atomically."""
    channels=tuple(channels)
    if (not channels or len(channels)!=len(set(channels)) or any(c not in CHANNELS for c in channels)
            or type(limit) is not int or not 1<=limit<=1000):
        raise ValueError("Invalid channels or limit (1-1000).")
    cutoff=(time.time() if now is None else now)-90*DAY
    db=None if path is None else _open(path)
    reports,records=[],[]
    try:
        for channel in channels:
            cursor=_bookmark(db,channel) if db is not None else None
            try:
                rows,info=_page(reader,channel,cursor,limit)
            except LogReadError as exc:
                reports.append(dict(channel=channel,status=exc.status,code=exc.code))
                continue
            except (ValueError, OverflowError, OSError) as exc:
                reports.append(dict(channel=channel,status="INVALID_PAGE",reason=type(exc).__name__))
                continue
            if db is not None:
                _save(db,channel,rows,cursor,info,cutoff)
            reports.append(info)
            records.extend(describe(r) for r in rows if db is None or r["occurred_at"]>=cutoff)
        records.sort(key=lambda r:r["occurred_at"],reverse=True)
        return {"preview":db is None,"channels":reports,"records":records,"recurring_in_result":recurring(records)}
    finally:
        if db is not None:
            db.close()


def history(path,limit=30,channel=None,event_id=None,provider=None):
    if type(limit) is not int or not 1<=limit<=1000:
        raise ValueError("History limit must be 1-1000.")
    sql="SELECT * FROM win_events WHERE 1=1"
    args=[]
    for key,val in (("channel",channel),("event_id",event_id),("provider",provider)):
        if val is not None:
            sql+=f" AND {key}=? COLLATE NOCASE"
            args.append(val)
    sql+=" ORDER BY occurred_at DESC,record_id DESC LIMIT ?"
    with closing(_open(path,True)) as db:
        db.execute("BEGIN")
        records=[]
        for r in db.execute(sql,(*args,limit)):
            records.append(describe(dict(dict(r),evidence=json.loads(r["evidence"]))))
        return {"integrity":db.execute("PRAGMA quick_check").fetchone()[0],
                "stored_total":db.execute("SELECT COUNT(*) FROM win_events").fetchone()[0],
                "records":records,"recurring_in_result":recurring(records)}


def usb_context(report,monitor_path,seconds=120):
    """Attach observations by time proximity only. Do not fetch raw device details."""
    if type(seconds) is not int or not 1<=seconds<=600:
        raise ValueError("Window must be 1 to 600 seconds.")
    uri=Path(monitor_path).resolve().as_uri()+"?mode=ro"
    with closing(sqlite3.connect(uri,uri=True,timeout=5)) as db:
        db.execute("BEGIN")
        if db.execute("PRAGMA user_version").fetchone()[0]!=1:
            raise ValueError("Expected Phase 10/11 monitoring database.")
        for row in report["records"]:
            if row["category"] not in ("disk_removal","storage","filesystem","driver"):
                continue
            t=row["occurred_at"]
            hits=db.execute("""SELECT occurred_at,kind FROM events
                WHERE occurred_at BETWEEN ? AND ? AND kind IN
                ('external_removed','external_connected','external_error_counter_increase')
                ORDER BY abs(occurred_at-?) LIMIT 10""",(t-seconds,t+seconds,t))
            row["nearby_usb_observations"]=[
                {"timestamp_utc":datetime.fromtimestamp(ts,timezone.utc).isoformat(),
                 "kind":k,"offset_seconds":round(ts-t,3)} for ts,k in hits]
    report["usb_context"]=f"Within +/-{seconds}s of log time; at most 10 rows each. Not a device match or cause."
    return report



def backfill_application_error_evidence(reader, path, limit=1000):
    """
    Enrich existing Application Error records from original Windows XML.

    Windows API lookups happen outside the SQLite write transaction.
    Only the evidence column is updated.
    """
    if type(limit) is not int or not 1 <= limit <= 5000:
        raise ValueError("Backfill limit must be 1-5000.")

    examined = 0
    updated = 0
    skipped = 0
    unchanged = 0

    # First, retrieve candidate rows without holding a write transaction.
    with closing(_open(path, True)) as db:
        rows = db.execute("""
            SELECT channel, record_id, provider, event_id, source_time
            FROM win_events
            WHERE channel = 'Application'
              AND event_id = 1000
              AND provider = 'Application Error' COLLATE NOCASE
            ORDER BY occurred_at DESC
            LIMIT ?
        """, (limit,)).fetchall()

    examined = len(rows)

    # Retrieve and validate original Windows XML outside SQLite's
    # write transaction. Unexpected Windows API errors are allowed
    # to propagate rather than being silently ignored.
    candidates = []

    for row in rows:
        xml = reader.lookup(row["channel"], row["record_id"])

        if not xml:
            skipped += 1
            continue

        try:
            item = normalize(xml, row["channel"])

            identity = (
                item["channel"],
                item["record_id"],
                item["provider"].casefold(),
                item["event_id"],
                item["source_time"],
            )

            stored_identity = (
                row["channel"],
                row["record_id"],
                row["provider"].casefold(),
                row["event_id"],
                row["source_time"],
            )

            if identity != stored_identity:
                skipped += 1
                continue

            evidence = item["evidence"]
            if not isinstance(evidence, dict):
                skipped += 1
                continue

            candidates.append((row, evidence))

        except (ValueError, TypeError, KeyError):
            skipped += 1

    # Only now acquire the SQLite write transaction.
    with closing(_open(path)) as db:
        db.execute("BEGIN IMMEDIATE")

        for row, new_evidence in candidates:
            current = db.execute("""
                SELECT evidence
                FROM win_events
                WHERE channel = ?
                  AND record_id = ?
                  AND provider = ?
                  AND event_id = ?
                  AND source_time = ?
            """, (
                row["channel"],
                row["record_id"],
                row["provider"],
                row["event_id"],
                row["source_time"],
            )).fetchone()

            if current is None:
                skipped += 1
                continue

            try:
                old_evidence = json.loads(current["evidence"] or "{}")
            except (ValueError, TypeError, json.JSONDecodeError):
                skipped += 1
                continue

            if not isinstance(old_evidence, dict):
                skipped += 1
                continue

            merged = dict(old_evidence)
            merged.update(new_evidence)

            if merged == old_evidence:
                unchanged += 1
                continue

            db.execute("""
                UPDATE win_events
                SET evidence = ?
                WHERE channel = ?
                  AND record_id = ?
                  AND provider = ?
                  AND event_id = ?
                  AND source_time = ?
            """, (
                json.dumps(merged, allow_nan=False),
                row["channel"],
                row["record_id"],
                row["provider"],
                row["event_id"],
                row["source_time"],
            ))

            updated += 1

        db.commit()

    return {
        "examined": examined,
        "updated": updated,
        "skipped": skipped,
        "unchanged": unchanged,
    }

