#!/usr/bin/env python3
"""bot_log.py - shared SQLite activity log for a multi-agent team.

Stdlib only. WAL mode, busy_timeout 5000 ms, so several agents can append safely.

Database path, in order:
  1. AGENT_TEAM_DB environment variable
  2. BOT_LOG_DB environment variable (legacy alias)
  3. ./data/bot-activity.db, relative to the current working directory

Local timestamps use AGENT_TEAM_TZ (IANA name, default UTC).

Agent names are free-form slugs (letters, digits, dot, underscore, hyphen).
Optionally restrict them with AGENT_TEAM_BOTS, a comma-separated allowlist.

  bot_log.py log --bot <name> --action <slug> --summary <str> [--target <str>] [--status ok|skipped|error|blocked] [--details <json>]
  bot_log.py recent [--bot <name>] [--action <slug>] [--target <str>] [--since-hours <float>] [--limit <int>] [--json]
  bot_log.py last [--bot <name>] [--action <slug>] [--target <str>] [--json]
  bot_log.py prune [--days <int>]
"""
import argparse
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DB_PATH = (
    os.environ.get("AGENT_TEAM_DB")
    or os.environ.get("BOT_LOG_DB")
    or os.path.join(".", "data", "bot-activity.db")
)
TZ_NAME = os.environ.get("AGENT_TEAM_TZ", "UTC")
try:
    LOCAL_TZ = ZoneInfo(TZ_NAME)
except (ZoneInfoNotFoundError, ValueError):
    print(f"error: AGENT_TEAM_TZ is not a valid IANA timezone: {TZ_NAME}", file=sys.stderr)
    sys.exit(2)

ALLOWED_BOTS = tuple(
    b.strip().lower() for b in os.environ.get("AGENT_TEAM_BOTS", "").split(",") if b.strip()
)
BOT_SLUG = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
STATUSES = ("ok", "skipped", "error", "blocked")

SCHEMA = """
CREATE TABLE IF NOT EXISTS activity_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts_utc TEXT NOT NULL,
  ts_local TEXT NOT NULL,
  bot TEXT NOT NULL,
  action TEXT NOT NULL,
  target TEXT DEFAULT '',
  status TEXT NOT NULL DEFAULT 'ok',
  summary TEXT NOT NULL,
  details_json TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_activity_ts ON activity_log(ts_utc DESC);
CREATE INDEX IF NOT EXISTS idx_activity_bot_action ON activity_log(bot, action, ts_utc DESC);
"""


def connect():
    parent = os.path.dirname(os.path.abspath(DB_PATH))
    os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000;")
    # Switching to WAL needs a brief exclusive lock; retry if another process is initializing.
    deadline = time.monotonic() + 10
    while True:
        try:
            mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
            if str(mode).lower() != "wal":
                conn.execute("PRAGMA journal_mode=WAL;")
            break
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower() and time.monotonic() < deadline:
                time.sleep(0.05)
                continue
            raise
    conn.executescript(SCHEMA)
    return conn


def now_stamps():
    now = datetime.now(timezone.utc)
    ts_utc = now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"
    local = now.astimezone(LOCAL_TZ)
    label = local.tzname() or TZ_NAME
    ts_local = local.strftime("%Y-%m-%d %H:%M ") + label
    return ts_utc, ts_local


def parse_utc(s):
    return datetime.strptime(s.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S.%f%z") if "." in s \
        else datetime.strptime(s.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S%z")


def norm_bot(v):
    b = v.strip().lower()
    if not BOT_SLUG.match(b):
        raise argparse.ArgumentTypeError(
            "bot must be a slug of letters, digits, dot, underscore, or hyphen"
        )
    if ALLOWED_BOTS and b not in ALLOWED_BOTS:
        raise argparse.ArgumentTypeError(f"bot must be one of {', '.join(ALLOWED_BOTS)}")
    return b


def filters(a):
    where, params = [], []
    if getattr(a, "bot", None):
        where.append("bot = ?")
        params.append(a.bot)
    if getattr(a, "action", None):
        where.append("action = ?")
        params.append(a.action)
    if getattr(a, "target", None) is not None:
        where.append("target = ?")
        params.append(a.target)
    return where, params


def row_dict(r):
    d = dict(r)
    try:
        d["details"] = json.loads(d["details_json"]) if d.get("details_json") else None
    except (ValueError, TypeError):
        d["details"] = d.get("details_json")
    d.pop("details_json", None)
    return d


def fmt_line(r):
    tgt = f" ({r['target']})" if r["target"] else ""
    return f"[{r['ts_local']}] {r['bot']} | {r['action']}{tgt} [{r['status']}] — {r['summary']}"


def cmd_log(a):
    details = ""
    if a.details is not None:
        try:
            json.loads(a.details)
        except ValueError as e:
            print(f"error: --details is not valid JSON: {e}", file=sys.stderr)
            return 2
        details = a.details
    if not a.summary.strip():
        print("error: --summary must not be empty", file=sys.stderr)
        return 2
    ts_utc, ts_local = now_stamps()
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        cur = conn.execute(
            "INSERT INTO activity_log (ts_utc, ts_local, bot, action, target, status, summary, details_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ts_utc, ts_local, a.bot, a.action.strip(), a.target or "", a.status, a.summary.strip(), details),
        )
        rid = cur.lastrowid
        conn.execute("COMMIT;")
    finally:
        conn.close()
    tgt = f" ({a.target})" if a.target else ""
    print(f"logged #{rid} [{ts_local}] {a.bot} | {a.action}{tgt} [{a.status}]")
    return 0


def cmd_recent(a):
    where, params = filters(a)
    if a.since_hours is not None:
        cutoff = datetime.now(timezone.utc) - timedelta(hours=a.since_hours)
        where.append("ts_utc >= ?")
        params.append(cutoff.strftime("%Y-%m-%dT%H:%M:%S.") + f"{cutoff.microsecond // 1000:03d}Z")
    sql = "SELECT * FROM activity_log"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY ts_utc DESC, id DESC LIMIT ?"
    params.append(max(a.limit, 0))
    conn = connect()
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    if a.json:
        print(json.dumps([row_dict(r) for r in rows], ensure_ascii=False, indent=2))
    elif not rows:
        print("No matching activity found.")
    else:
        for r in rows:
            print(fmt_line(r))
    return 0


def cmd_last(a):
    where, params = filters(a)
    sql = "SELECT * FROM activity_log"
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY ts_utc DESC, id DESC LIMIT 1"
    conn = connect()
    try:
        r = conn.execute(sql, params).fetchone()
    finally:
        conn.close()
    if r is None:
        print("{}" if a.json else "No matching activity found.")
        return 0
    age = (datetime.now(timezone.utc) - parse_utc(r["ts_utc"])).total_seconds() / 60.0
    age = round(max(age, 0.0), 1)
    if a.json:
        d = row_dict(r)
        d["age_minutes"] = age
        print(json.dumps(d, ensure_ascii=False, indent=2))
    else:
        print(fmt_line(r) + f"  ({age} min ago)")
    return 0


def cmd_prune(a):
    if a.days < 0:
        print("error: --days must be >= 0", file=sys.stderr)
        return 2
    cutoff = datetime.now(timezone.utc) - timedelta(days=a.days)
    cutoff_s = cutoff.strftime("%Y-%m-%dT%H:%M:%S.") + f"{cutoff.microsecond // 1000:03d}Z"
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE;")
        cur = conn.execute("DELETE FROM activity_log WHERE ts_utc < ?", (cutoff_s,))
        n = cur.rowcount
        conn.execute("COMMIT;")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
    finally:
        conn.close()
    print(f"pruned {n} entr{'y' if n == 1 else 'ies'} older than {a.days} days")
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="bot_log.py", description="Shared SQLite activity log for a multi-agent team.")
    sub = p.add_subparsers(dest="cmd", required=True)

    lg = sub.add_parser("log", help="append one activity entry")
    lg.add_argument("--bot", required=True, type=norm_bot)
    lg.add_argument("--action", required=True, help="short slug, e.g. inbox-check")
    lg.add_argument("--target", default="")
    lg.add_argument("--status", default="ok", choices=STATUSES)
    lg.add_argument("--summary", required=True)
    lg.add_argument("--details", default=None, help="optional JSON string")
    lg.set_defaults(func=cmd_log)

    rc = sub.add_parser("recent", help="newest-first list of entries")
    rc.add_argument("--bot", type=norm_bot)
    rc.add_argument("--action")
    rc.add_argument("--target")
    rc.add_argument("--since-hours", type=float)
    rc.add_argument("--limit", type=int, default=20)
    rc.add_argument("--json", action="store_true")
    rc.set_defaults(func=cmd_recent)

    ls = sub.add_parser("last", help="most recent matching entry with age_minutes")
    ls.add_argument("--bot", type=norm_bot)
    ls.add_argument("--action")
    ls.add_argument("--target")
    ls.add_argument("--json", action="store_true")
    ls.set_defaults(func=cmd_last)

    pr = sub.add_parser("prune", help="delete entries older than N days")
    pr.add_argument("--days", type=int, default=90)
    pr.set_defaults(func=cmd_prune)
    return p


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        return a.func(a)
    except sqlite3.Error as e:
        print(f"error: database: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
