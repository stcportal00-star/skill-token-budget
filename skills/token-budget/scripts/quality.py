#!/usr/bin/env python3
"""Quality PROXIES from transcripts, per local day. Stdlib only. Counts only, never message text.

  python quality.py --since 2026-11-01 [--json out.json]

These are proxies, not precision: a tool error or a re-edit is a hint that work was redone, not proof of a wrong answer.
Measured (counted from the transcript):
  tool_calls, tool_errors, tool_error_rate   tool results flagged is_error
  edits, files_edited, rework_ratio          (edits - distinct files) / edits: files edited more than once in a day
  test_runs, test_failures                   Bash commands matching a test runner whose result was an error
  interrupted                                tool results the user interrupted
  sub_error_rate / main_error_rate           the same error rate for subagent lines vs the main thread
NOT measured (no reliable signal in a transcript): whether an answer was correct, user corrections, reviewer verdicts.
For real precision use precision.py (a known-answer benchmark).
"""
import argparse
import glob
import json
import os
import re
import sys
from collections import defaultdict
from datetime import datetime

EDIT_TOOLS = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
TEST_CMD = re.compile(r"\b(pytest|unittest|node\s+--test|npm\s+(run\s+)?test|pnpm\s+test|yarn\s+test|gradle\w*\s+.*test|mvn\s+.*test|go\s+test|cargo\s+test|jest|vitest)\b")


def parse_ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return None


def scan(root, since=None, until=None):
    """Return {local_date_iso: metrics}. since/until are aware datetimes (until exclusive)."""
    uses = {}      # tool_use id -> (day, name, file, is_test, sidechain)
    results = {}   # tool_use id -> (is_error, interrupted)
    for path in glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True):
        try:
            fh = open(path, encoding="utf8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"tool_use"' not in line and '"tool_result"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                ts = parse_ts(d.get("timestamp"))
                if ts is None or (since and ts < since) or (until and ts >= until):
                    continue
                m = d.get("message")
                if not isinstance(m, dict) or not isinstance(m.get("content"), list):
                    continue
                side = bool(d.get("isSidechain"))
                for b in m["content"]:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "tool_use" and d.get("type") == "assistant":
                        inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                        cmd = inp.get("command") if b.get("name") in ("Bash", "PowerShell") else None
                        uses[b.get("id")] = (ts.astimezone().date().isoformat(), b.get("name"),
                                             inp.get("file_path") or inp.get("notebook_path"),
                                             bool(isinstance(cmd, str) and TEST_CMD.search(cmd)), side)
                    elif b.get("type") == "tool_result" and d.get("type") == "user":
                        tur = d.get("toolUseResult")
                        results[b.get("tool_use_id")] = (bool(b.get("is_error")),
                                                         bool(isinstance(tur, dict) and tur.get("interrupted")))
    per = defaultdict(lambda: defaultdict(int))
    edited = defaultdict(lambda: defaultdict(int))
    for uid, (day, name, fpath, is_test, side) in uses.items():
        if uid not in results:
            continue  # call without a recorded result: not counted either way
        err, intr = results[uid]
        p = per[day]
        p["tool_calls"] += 1
        p["tool_errors"] += err
        p["interrupted"] += intr
        k = "sub" if side else "main"
        p[k + "_calls"] += 1
        p[k + "_errors"] += err
        if name in EDIT_TOOLS and fpath and not err:
            edited[day][fpath] += 1
        if is_test:
            p["test_runs"] += 1
            p["test_failures"] += err
    out = {}
    for day, p in per.items():
        e = sum(edited[day].values())
        f = len(edited[day])
        out[day] = {
            "tool_calls": p["tool_calls"], "tool_errors": p["tool_errors"],
            "tool_error_rate": p["tool_errors"] / p["tool_calls"],
            "main_error_rate": (p["main_errors"] / p["main_calls"]) if p["main_calls"] else None,
            "sub_error_rate": (p["sub_errors"] / p["sub_calls"]) if p["sub_calls"] else None,
            "edits": e, "files_edited": f, "rework_ratio": ((e - f) / e) if e else None,
            "test_runs": p["test_runs"], "test_failures": p["test_failures"],
            "interrupted": p["interrupted"],
        }
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="~/.claude/projects")
    ap.add_argument("--since")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    since = datetime.strptime(a.since, "%Y-%m-%d").astimezone() if a.since else None
    res = scan(os.path.expanduser(a.root), since, None)
    if not res:
        print("MISSING: no tool calls with results in this window.")
        return 2
    print("%-11s %6s %7s %8s %8s %6s %6s" % ("day", "calls", "err%", "rework%", "tests", "fail", "intr"))
    for day in sorted(res):
        r = res[day]
        print("%-11s %6d %6.1f%% %7s %8d %6d %6d" % (day, r["tool_calls"], 100 * r["tool_error_rate"],
              ("%.0f%%" % (100 * r["rework_ratio"])) if r["rework_ratio"] is not None else "MISSING",
              r["test_runs"], r["test_failures"], r["interrupted"]))
    if a.json:
        with open(a.json, "w", encoding="utf8") as f:
            json.dump(res, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
