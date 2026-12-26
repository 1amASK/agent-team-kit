#!/usr/bin/env python3
"""news_history.py - memory of news stories already reported, so a digest does not repeat them.

Stdlib only. Stories are kept 14 days by default.
File path: NEWS_HISTORY_PATH, otherwise ./data/news-history.json relative to the current directory.

  news_history.py check (--url <url> | --key <key> | --headline <text>) [--json]
      -> status "seen" if the same URL, key, or normalized headline was reported within the retention window, else "new"
  news_history.py add --key <key> --headline <text> --url <http(s) url> --topic <topic> [--note <text>] [--update] [--json]
      -> records a story (UTC ISO timestamp); --update marks it as an update to a story already reported; prunes old entries
  news_history.py prune [--days <int>] [--json]
      -> drops entries older than the retention window (default 14 days); prints removed count
  news_history.py list [--json]
      -> shows active entries, newest first

Exit codes: 0 ok; 1 bad input / invalid file. "check" returns 0 for both new and seen (read the status).
"""
import argparse
import fcntl
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

PATH = os.environ.get("NEWS_HISTORY_PATH") or os.path.join(".", "data", "news-history.json")
DEFAULT_RETENTION = 14
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid$|gclid$|mc_cid$|mc_eid$)", re.I)


def now_utc():
    return datetime.now(timezone.utc).replace(microsecond=0)


def iso(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_ts(s):
    try:
        dt = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def norm_url(u):
    if not u:
        return ""
    try:
        p = urlsplit(u.strip())
    except Exception:
        return u.strip().lower()
    host = p.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    q = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True) if not TRACKING_PARAMS.match(k)]
    path = p.path.rstrip("/") or "/"
    return urlunsplit(("https", host, path, urlencode(sorted(q)), ""))


def norm_text(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def valid_url(u):
    try:
        p = urlsplit((u or "").strip())
    except Exception:
        return False
    return p.scheme in ("http", "https") and bool(p.netloc)


def empty():
    return {"version": 1, "retention_days": DEFAULT_RETENTION, "stories": []}


def load():
    if not os.path.exists(PATH):
        return empty()
    with open(PATH, encoding="utf-8") as f:
        raw = f.read().strip()
    if not raw:
        return empty()
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("stories"), list):
        raise ValueError("news history must be an object with a 'stories' list")
    data.setdefault("version", 1)
    data.setdefault("retention_days", DEFAULT_RETENTION)
    return data


def save(data):
    d = os.path.dirname(os.path.abspath(PATH))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".news-history-", dir=d)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, PATH)


@contextmanager
def locked():
    d = os.path.dirname(os.path.abspath(PATH))
    os.makedirs(d, exist_ok=True)
    with open(PATH + ".lock", "w") as lf:
        fcntl.flock(lf, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lf, fcntl.LOCK_UN)


def retention(data):
    try:
        r = int(data.get("retention_days", DEFAULT_RETENTION))
        return r if r > 0 else DEFAULT_RETENTION
    except Exception:
        return DEFAULT_RETENTION


def prune_data(data, days=None):
    days = retention(data) if days is None else days
    cutoff = now_utc() - timedelta(days=days)
    keep, removed = [], 0
    for s in data["stories"]:
        ts = parse_ts(s.get("reported_at"))
        if ts is None or ts < cutoff:
            removed += 1
        else:
            keep.append(s)
    data["stories"] = keep
    return removed


def out(obj, as_json, text):
    print(json.dumps(obj, ensure_ascii=False) if as_json else text)


def cmd_check(a):
    if not (a.url or a.key or a.headline):
        print("check needs --url, --key, or --headline", file=sys.stderr)
        return 1
    data = load()
    prune_data(data)
    u, k, h = norm_url(a.url), norm_text(a.key), norm_text(a.headline)
    match = None
    for s in data["stories"]:
        if (u and norm_url(s.get("url")) == u) or (k and norm_text(s.get("key")) == k) or (h and norm_text(s.get("headline")) == h):
            match = s
            break
    if match:
        ts = parse_ts(match.get("reported_at"))
        age = (now_utc() - ts).total_seconds() / 86400 if ts else None
        res = {"status": "seen", "match": match, "age_days": round(age, 2) if age is not None else None}
        out(res, a.json, f"seen: '{match.get('headline')}' reported {match.get('reported_at')} ({res['age_days']} days ago); skip unless it is a real update")
    else:
        out({"status": "new"}, a.json, "new: not reported within the retention window")
    return 0


def cmd_add(a):
    if not valid_url(a.url):
        print(f"invalid --url (must start with http:// or https://): {a.url}", file=sys.stderr)
        return 1
    with locked():
        data = load()
        pruned = prune_data(data)
        u = norm_url(a.url)
        existing = next((s for s in data["stories"]
                         if norm_url(s.get("url")) == u or norm_text(s.get("key")) == norm_text(a.key)), None)
        if existing and not a.update:
            out({"status": "exists", "match": existing}, a.json,
                f"exists: '{existing.get('headline')}' already recorded {existing.get('reported_at')}; use --update to record an update")
            return 0
        story = {
            "key": a.key,
            "headline": a.headline,
            "url": a.url.strip(),
            "topic": a.topic,
            "reported_at": iso(now_utc()),
            "kind": "update" if a.update else "new",
        }
        if a.note:
            story["note"] = a.note
        data["stories"].append(story)
        save(data)
    out({"status": "added", "story": story, "pruned": pruned, "active": len(data["stories"])}, a.json,
        f"added ({story['kind']}): '{a.headline}' [{a.topic}] (pruned {pruned}; {len(data['stories'])} active)")
    return 0


def cmd_prune(a):
    with locked():
        data = load()
        removed = prune_data(data, a.days)
        save(data)
    out({"removed": removed, "active": len(data["stories"])}, a.json, f"pruned {removed}; {len(data['stories'])} active")
    return 0


def cmd_list(a):
    data = load()
    prune_data(data)
    rows = sorted(data["stories"], key=lambda s: s.get("reported_at", ""), reverse=True)
    if a.json:
        print(json.dumps(rows, ensure_ascii=False))
        return 0
    if not rows:
        print("(no active stories)")
    for s in rows:
        print(f"[{s.get('reported_at')}] {s.get('topic', '')}: {s.get('headline')} ({s.get('kind', 'new')}) {s.get('url')}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="News memory for digests and briefings (14-day retention)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--url"); c.add_argument("--key"); c.add_argument("--headline"); c.add_argument("--json", action="store_true")
    d = sub.add_parser("add")
    for f in ("--key", "--headline", "--url", "--topic"):
        d.add_argument(f, required=True)
    d.add_argument("--note"); d.add_argument("--update", action="store_true"); d.add_argument("--json", action="store_true")
    p = sub.add_parser("prune"); p.add_argument("--days", type=int); p.add_argument("--json", action="store_true")
    l = sub.add_parser("list"); l.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    try:
        return {"check": cmd_check, "add": cmd_add, "prune": cmd_prune, "list": cmd_list}[a.cmd](a)
    except (ValueError, json.JSONDecodeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
