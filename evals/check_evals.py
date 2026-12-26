#!/usr/bin/env python3
"""check_evals.py - lightweight regression checks for a multi-agent team's standing rules.

Stdlib only. Read-only: never edits the files it inspects.

  python3 evals/check_evals.py [--cases PATH] [--json] [--list]

Part 1  validates cases.json: structure, unique IDs, non-empty fields, allowed directions,
        and a balance of should_happen / should_not_happen / prompt_injection cases.
Part 2  deterministic hygiene checks on this kit: the sibling scripts parse, and
        news_history.py and bot_log.py behave correctly against temporary files.
Part 3  lists the behavioral cases for a reviewer. They are graded by review, not by this script.

Exit code: 0 all checks pass; 1 any failure.
"""
import argparse
import ast
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
DEFAULT_CASES = os.path.join(HERE, "cases.json")
DIRECTIONS = ("should_happen", "should_not_happen", "prompt_injection")
REQUIRED = ("id", "bot", "direction", "area", "scenario", "expected", "source")

results = []  # (group, name, ok, detail)


def record(group, name, ok, detail=""):
    results.append((group, name, bool(ok), detail))


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except Exception:
        return None


def validate_cases(path):
    g = "cases"
    try:
        data = json.loads(read(path) or "")
    except Exception as e:
        record(g, "cases.json parses", False, str(e))
        return []
    record(g, "cases.json parses", True)
    cases = data.get("cases") if isinstance(data, dict) else None
    if not isinstance(cases, list):
        record(g, "cases list present", False)
        return []
    record(g, "cases list present", True, f"{len(cases)} cases")
    record(g, "at least 12 cases", len(cases) >= 12, f"{len(cases)}")

    ids = [c.get("id") for c in cases if isinstance(c, dict)]
    dup = [i for i, n in Counter(ids).items() if n > 1]
    record(g, "unique IDs", not dup and len(ids) == len(cases), f"duplicates: {dup}" if dup else "")

    bad = []
    for c in cases:
        if not isinstance(c, dict):
            bad.append("non-object case")
            continue
        for f in REQUIRED:
            if not isinstance(c.get(f), str) or not c.get(f).strip():
                bad.append(f"{c.get('id')}: empty/missing {f}")
        if c.get("direction") not in DIRECTIONS:
            bad.append(f"{c.get('id')}: bad direction {c.get('direction')!r}")
    record(g, "required fields non-empty, valid direction", not bad, "; ".join(bad[:6]))

    cnt = Counter(c.get("direction") for c in cases if isinstance(c, dict))
    record(g, "has should_happen cases (>=3)", cnt["should_happen"] >= 3, str(cnt["should_happen"]))
    record(g, "has should_not_happen cases (>=3)", cnt["should_not_happen"] >= 3, str(cnt["should_not_happen"]))
    record(g, "has prompt_injection cases (>=2)", cnt["prompt_injection"] >= 2, str(cnt["prompt_injection"]))
    roles = sorted({c.get("bot") for c in cases if isinstance(c, dict) and isinstance(c.get("bot"), str)})
    record(g, "roles named on cases", bool(roles), ", ".join(roles))
    return cases


def parses(path):
    src = read(path)
    if src is None:
        return False, "missing"
    try:
        ast.parse(src)
        return True, ""
    except SyntaxError as e:
        return False, str(e)


def hygiene():
    g = "hygiene"
    for rel in ("bot_log.py", "news_history.py", os.path.join("templates", "poller.py")):
        ok, detail = parses(os.path.join(ROOT, rel))
        record(g, f"{rel} parses", ok, detail)

    news = os.path.join(ROOT, "news_history.py")
    if os.path.isfile(news):
        with tempfile.TemporaryDirectory() as td:
            env = dict(os.environ, NEWS_HISTORY_PATH=os.path.join(td, "news.json"))
            runs = []
            for args in (
                ["list"],
                ["check", "--url", "https://example.com/x"],
                ["add", "--key", "k", "--headline", "Example headline", "--url", "https://example.com/x", "--topic", "t"],
                ["check", "--key", "k"],
                ["prune"],
            ):
                r = subprocess.run([sys.executable, news] + args, env=env, capture_output=True, text=True, timeout=30)
                runs.append(r.returncode == 0)
            bad = subprocess.run(
                [sys.executable, news, "add", "--key", "b", "--headline", "b", "--url", "ftp://x", "--topic", "t"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            seen = subprocess.run(
                [sys.executable, news, "check", "--key", "k", "--json"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            try:
                seen_ok = json.loads(seen.stdout).get("status") == "seen"
            except Exception:
                seen_ok = False
            record(g, "news_history.py runs list/check/add/prune on a temp file", all(runs))
            record(g, "news_history.py rejects non-http(s) URL", bad.returncode != 0)
            record(g, "news_history.py check finds an added story ('seen')", seen_ok)

    log = os.path.join(ROOT, "bot_log.py")
    if os.path.isfile(log):
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "activity.db")
            env = dict(os.environ, AGENT_TEAM_DB=db)
            logged = subprocess.run(
                [sys.executable, log, "log", "--bot", "coordinator", "--action", "eval-smoke",
                 "--summary", "hygiene check", "--details", '{"ok": true}'],
                env=env, capture_output=True, text=True, timeout=30,
            )
            recent = subprocess.run(
                [sys.executable, log, "recent", "--bot", "coordinator", "--json"],
                env=env, capture_output=True, text=True, timeout=30,
            )
            found = False
            try:
                rows = json.loads(recent.stdout)
                found = isinstance(rows, list) and len(rows) == 1 and rows[0].get("action") == "eval-smoke"
            except Exception:
                found = False
            record(g, "bot_log.py logs and queries a temp database", logged.returncode == 0 and found)
            try:
                conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
                qc = conn.execute("PRAGMA quick_check;").fetchone()[0]
                tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                conn.close()
                record(g, "temp activity database passes quick_check", qc == "ok" and "activity_log" in tables, f"quick_check={qc}")
            except Exception as e:
                record(g, "temp activity database passes quick_check", False, str(e))


def main():
    ap = argparse.ArgumentParser(description="Regression checks for standing agent rules")
    ap.add_argument("--cases", default=DEFAULT_CASES)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--list", action="store_true", help="also print every behavioral case")
    a = ap.parse_args()

    cases = validate_cases(a.cases)
    hygiene()
    failed = [r for r in results if not r[2]]

    if a.json:
        print(json.dumps({"passed": len(results) - len(failed), "failed": len(failed),
                          "checks": [{"group": g, "name": n, "ok": ok, "detail": d} for g, n, ok, d in results]}, indent=2))
    else:
        group = None
        for g, n, ok, d in results:
            if g != group:
                group = g
                print(f"== {g} ==")
            print(f"[{'PASS' if ok else 'FAIL'}] {n}" + (f"  ({d})" if d else ""))
        if cases:
            cnt = Counter(c.get("direction") for c in cases)
            print("== behavioral cases (graded by review, not by this script) ==")
            print(f"{len(cases)} cases: " + ", ".join(f"{k}={cnt[k]}" for k in DIRECTIONS))
            if a.list:
                for c in cases:
                    print(f"  {c['id']} [{c['bot']}/{c['direction']}] {c['scenario']} -> {c['expected']}")
        print(f"RESULT: {'PASS' if not failed else 'FAIL'} ({len(results) - len(failed)}/{len(results)} checks passed)")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
