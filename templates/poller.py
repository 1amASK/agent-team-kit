#!/usr/bin/env python3
"""poller.py - stdlib 2-layer poller starter.

Layer 1 (this script, zero model tokens):
  Fetch a URL, feed, or local file, hash the bytes with SHA-256, and compare
  that hash with a persistent JSON state file.
  - No change: exit 0 and print nothing.
  - First observation: store a baseline, exit 0, and print nothing
    (pass --notify-first to treat the first observation as a change).
  - Real change: POST a JSON payload to POLLER_WEBHOOK_URL, then update state.

Layer 2 (your agent):
  The webhook wakes an agent only when layer 1 saw a real diff.
  This script never calls a model.

State path: --state, else POLLER_STATE, else ./data/poller-state.json
relative to the current working directory. Do not point state at a temporary
directory that is cleared between runs.

Webhook: POLLER_WEBHOOK_URL. Optional POLLER_WEBHOOK_SECRET is sent as
Authorization: Bearer <secret>. The secret is never written to state or stdout.

  python3 templates/poller.py --source https://example.com/feed.xml --name example-feed
  python3 templates/poller.py --source ./watched.txt --name local-file

Exit codes:
  0  no change, baseline stored, or change delivered
  1  fetch or state error
  2  change detected but the webhook is missing or the POST failed
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone

DEFAULT_STATE = os.path.join(".", "data", "poller-state.json")
USER_AGENT = "agent-team-kit-poller/1.0"


def utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def state_path(cli_state):
    return cli_state or os.environ.get("POLLER_STATE") or DEFAULT_STATE


def load_state(path):
    if not os.path.exists(path):
        return {"version": 1, "sources": {}}
    with open(path, encoding="utf-8") as f:
        raw = f.read().strip()
    if not raw:
        return {"version": 1, "sources": {}}
    data = json.loads(raw)
    if not isinstance(data, dict) or not isinstance(data.get("sources"), dict):
        raise ValueError("state file must be an object with a 'sources' object")
    return data


def save_state(path, data):
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".poller-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def fetch(source, timeout):
    if source.startswith("http://") or source.startswith("https://"):
        req = urllib.request.Request(source, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    if source.startswith("file://"):
        source = source[len("file://"):]
    with open(source, "rb") as f:
        return f.read()


def post_webhook(url, secret, payload, timeout):
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
    if secret:
        headers["Authorization"] = "Bearer " + secret
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read()
        return resp.status


def main(argv=None):
    ap = argparse.ArgumentParser(description="Poll a URL, feed, or file and wake a webhook only on a real change.")
    ap.add_argument("--source", required=True, help="http(s) URL, file:// URL, or local file path")
    ap.add_argument("--name", default="", help="stable id for this source (default: the source itself)")
    ap.add_argument("--state", default="", help="persistent JSON state file")
    ap.add_argument("--timeout", type=float, default=30)
    ap.add_argument("--notify-first", action="store_true", help="treat the first observation as a change")
    a = ap.parse_args(argv)

    name = a.name or a.source
    path = state_path(a.state)

    try:
        blob = fetch(a.source, a.timeout)
    except (OSError, urllib.error.URLError, ValueError) as e:
        print(f"error: fetch failed: {e}", file=sys.stderr)
        return 1

    digest = hashlib.sha256(blob).hexdigest()
    try:
        state = load_state(path)
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"error: state file: {e}", file=sys.stderr)
        return 1

    previous = state["sources"].get(name)
    previous_hash = previous.get("sha256") if isinstance(previous, dict) else None

    if previous_hash == digest:
        return 0

    first = previous_hash is None
    if first and not a.notify_first:
        state["sources"][name] = {
            "source": a.source,
            "sha256": digest,
            "bytes": len(blob),
            "checked_at": utc_now(),
        }
        try:
            save_state(path, state)
        except OSError as e:
            print(f"error: could not write state: {e}", file=sys.stderr)
            return 1
        return 0

    webhook = os.environ.get("POLLER_WEBHOOK_URL", "").strip()
    payload = {
        "event": "changed",
        "name": name,
        "source": a.source,
        "previous_sha256": previous_hash,
        "sha256": digest,
        "bytes": len(blob),
        "changed_at": utc_now(),
        "first_observation": first,
    }
    if not webhook:
        print("error: change detected but POLLER_WEBHOOK_URL is not set", file=sys.stderr)
        return 2
    try:
        status = post_webhook(webhook, os.environ.get("POLLER_WEBHOOK_SECRET", ""), payload, a.timeout)
        if status < 200 or status >= 300:
            print(f"error: webhook returned HTTP {status}", file=sys.stderr)
            return 2
    except (OSError, urllib.error.URLError) as e:
        print(f"error: webhook POST failed: {e}", file=sys.stderr)
        return 2

    state["sources"][name] = {
        "source": a.source,
        "sha256": digest,
        "bytes": len(blob),
        "checked_at": payload["changed_at"],
    }
    try:
        save_state(path, state)
    except OSError as e:
        print(f"error: could not write state: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
