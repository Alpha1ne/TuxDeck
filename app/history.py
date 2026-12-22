#!/usr/bin/python3
"""History: keeps CPU, memory, disk, load and network readings for 31 days.

Run as a service (`history.py run`), it takes one reading every 30 seconds and stores it in a small
SQLite file. The dashboard (bridge.py) reads that file with `read()` to draw the History page.
Standard library only. Nothing here is secret: the file holds only these six numbers per reading.
"""
import importlib.util
import math
import os
import signal
import sqlite3
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DB = os.environ.get("TUXDECK_HISTORY_DB", "/var/lib/tuxdeck-history/history.db")
SAMPLE_SECONDS = 30
KEEP_DAYS = 31
HOURS = (1, 6, 24, 168, 720)   # the ranges the page offers
POINTS = 240                   # about this many points are sent for a chart
GAP = 3                        # a chart line breaks after this many missing readings in a row
# ts, cpu %, ram %, disk %, load (1 min), network in and out (bytes a second)
COLUMNS = ("cpu", "ram", "disk", "load", "net_in", "net_out")


def connect(path=None, read_only=False):
    path = path or DB
    if read_only:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3)
    return sqlite3.connect(path, timeout=10)


def setup(db):
    db.execute("PRAGMA journal_mode=DELETE")
    db.execute("CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, cpu REAL, ram REAL, disk REAL, "
               "load REAL, net_in REAL, net_out REAL)")


def store(sample, path=None, now=None):
    """Save one reading (a dict from bridge.snapshot) and drop readings older than KEEP_DAYS."""
    now = int(now if now is not None else time.time())
    row = (now, float(sample["cpu_percent"]), float(sample["ram_percent"]), float(sample["disk_percent"]),
           float(sample["load"][0]), float(sample["net_in"]), float(sample["net_out"]))
    db = connect(path)
    try:
        setup(db)
        db.execute("INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?,?)", row)
        if now % 3600 < SAMPLE_SECONDS:  # tidy up once an hour
            db.execute("DELETE FROM samples WHERE ts < ?", (now - KEEP_DAYS * 86400,))
        db.commit()
    finally:
        db.close()


def read(hours, path=None, now=None):
    """Readings for the last `hours` hours, averaged into about POINTS points.

    Returns {"hours", "bucket", "points": [[ts, cpu, ram, disk, load, in, out, cpu_peak, in_peak, out_peak], ...],
    "summary": {...}} or {"error": "missing" | "unreadable"}. A gap (the service was off) is a None point."""
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        return {"error": "unreadable"}
    if hours not in HOURS:
        return {"error": "unreadable"}
    path = path or DB
    if not os.path.exists(path):
        return {"error": "missing"}
    now = int(now if now is not None else time.time())
    bucket = max(SAMPLE_SECONDS, math.ceil(hours * 3600 / POINTS / SAMPLE_SECONDS) * SAMPLE_SECONDS)
    since = now - hours * 3600
    try:
        db = connect(path, read_only=True)
        try:
            rows = db.execute(
                "SELECT ts / ? * ?, AVG(cpu), AVG(ram), AVG(disk), AVG(load), AVG(net_in), AVG(net_out), "
                "MAX(cpu), MAX(net_in), MAX(net_out), COUNT(*) FROM samples WHERE ts >= ? AND ts <= ? "
                "GROUP BY ts / ? ORDER BY 1", (bucket, bucket, since, now, bucket)).fetchall()
            first = db.execute("SELECT MIN(ts) FROM samples").fetchone()[0]
        finally:
            db.close()
    except sqlite3.Error:
        return {"error": "unreadable"}
    points, last = [], None
    for row in rows:
        if last is not None and row[0] - last > bucket * GAP:
            points.append(None)
        points.append([int(row[0])] + [round(v, 2) for v in row[1:10]])
        last = row[0]
    return {"hours": hours, "bucket": bucket, "now": now, "first": first, "points": points,
            "summary": summarise([p for p in points if p])}


def summarise(points):
    """Average and highest value of each reading over the range."""
    if not points:
        return {}
    out = {}
    for i, name in enumerate(COLUMNS, start=1):
        values = [p[i] for p in points]
        out[name] = {"avg": round(sum(values) / len(values), 2), "max": round(max(values), 2)}
    out["cpu"]["max"] = max(p[7] for p in points)
    out["net_in"]["max"] = max(p[8] for p in points)
    out["net_out"]["max"] = max(p[9] for p in points)
    return out


def load_bridge():
    spec = importlib.util.spec_from_file_location("tuxdeck_bridge", os.path.join(HERE, "bridge.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_forever(path=None, interval=SAMPLE_SECONDS):
    bridge = load_bridge()
    previous = (bridge.cpu_times(), bridge.network_bytes(), time.monotonic())
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(1))
    while not stop:
        time.sleep(interval)  # rates need two readings, so the first one is taken after one wait
        try:
            data, previous = bridge.snapshot(previous)
            store(data, path)
        except (OSError, sqlite3.Error, KeyError, ValueError) as error:
            print(f"history: skipped one reading: {error}", file=sys.stderr, flush=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["run"]:
        run_forever()
    else:
        print("usage: history.py run", file=sys.stderr)
        sys.exit(2)
