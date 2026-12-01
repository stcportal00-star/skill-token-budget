#!/usr/bin/env python3
"""Measure Claude Code token use from local transcripts. Stdlib only. Read-only.

Reads ~/.claude/projects/**/*.jsonl (main and subagent transcripts), counts each API
request once (dedupe by requestId, keep the line with most output), and reports
tokens, estimated cost, cache hit share and cost per session.

  python usage_report.py report --since 2026-11-01 --until 2026-12-01 --json before.json
  python usage_report.py compare before.json after.json --goal-pct 30

Never prints message text, only counts. Cost is an ESTIMATE from prices.json (declared).
"""
import argparse
import glob
import json
import os
import sys
from collections import defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))


def load_prices(path=None):
    with open(path or os.path.join(HERE, "prices.json"), encoding="utf8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def iter_requests(root, since=None, until=None, project=None):
    """Return one record per distinct API request."""
    best = {}
    for path in glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True):
        if project and project not in path:
            continue
        try:
            fh = open(path, encoding="utf8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"usage"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                m = d.get("message")
                if d.get("type") != "assistant" or not isinstance(m, dict):
                    continue
                u = m.get("usage")
                ts = parse_ts(d.get("timestamp"))
                if not u or ts is None:
                    continue
                if (since and ts < since) or (until and ts >= until):
                    continue
                key = d.get("requestId") or d.get("uuid") or (path, line[:64])
                rec = {
                    "ts": ts, "model": m.get("model") or "MISSING",
                    "session": d.get("sessionId") or os.path.basename(path),
                    "sidechain": bool(d.get("isSidechain")),
                    "in": u.get("input_tokens", 0) or 0,
                    "out": u.get("output_tokens", 0) or 0,
                    "cr": u.get("cache_read_input_tokens", 0) or 0,
                    "cw": u.get("cache_creation_input_tokens", 0) or 0,
                    "cw1h": (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens", 0) or 0,
                }
                if key not in best or rec["out"] >= best[key]["out"]:
                    best[key] = rec
    return list(best.values())


def cost(rec, prices):
    p = prices.get(rec["model"])
    if not p:
        return None
    w1 = min(rec["cw1h"], rec["cw"])
    w5 = rec["cw"] - w1
    return (rec["in"] * p["in"] + rec["out"] * p["out"]
            + rec["cr"] * p["in"] * p["cache_read_x"]
            + w5 * p["in"] * p["write_5m_x"] + w1 * p["in"] * p["write_1h_x"]) / 1e6


def summarize(reqs, prices):
    tot = defaultdict(float)
    sess = defaultdict(lambda: defaultdict(float))
    missing = defaultdict(int)
    for r in reqs:
        c = cost(r, prices)
        for bucket in (tot, sess[r["session"]]):
            bucket["requests"] += 1
            for k in ("in", "out", "cr", "cw"):
                bucket[k] += r[k]
            bucket["sidechain_requests"] += r["sidechain"]
            if c is None:
                bucket["unpriced_requests"] += 1
            else:
                bucket["cost_usd_estimate"] += c
        if c is None:
            missing[r["model"]] += 1
    inp = tot["in"] + tot["cr"] + tot["cw"]
    out = {
        "tag": "measured: token counts. estimate: cost (declared list prices in prices.json).",
        "totals": dict(tot),
        "cache_hit_share": (tot["cr"] / inp) if inp else None,
        "models_without_price_cost_MISSING": dict(missing),
        "sessions": {s: dict(v) for s, v in sess.items()},
    }
    priced = tot["requests"] - tot["unpriced_requests"]
    out["cost_per_request_estimate"] = (tot["cost_usd_estimate"] / priced) if priced > 0 else None
    return out


def cmd_report(a):
    root = os.path.expanduser(a.root)
    since = parse_ts(a.since + "T00:00:00+00:00") if a.since else None
    until = parse_ts(a.until + "T00:00:00+00:00") if a.until else None
    reqs = iter_requests(root, since, until, a.project)
    if not reqs:
        print("MISSING: no usage lines under %s for this window. Transcripts are deleted after "
              "cleanupPeriodDays (default 30), so older usage cannot be recovered." % root)
        return 2
    s = summarize(reqs, load_prices(a.prices))
    s["window"] = {"since": a.since, "until": a.until, "project_filter": a.project}
    t = s["totals"]
    print("requests %d | fresh input %d | cache read %d | cache write %d | output %d"
          % (t["requests"], t["in"], t["cr"], t["cw"], t["out"]))
    print("cache hit share %.1f%% | est. cost $%.2f | unpriced requests %d"
          % (100 * (s["cache_hit_share"] or 0), t.get("cost_usd_estimate", 0), t.get("unpriced_requests", 0)))
    print("top sessions by est. cost:")
    rows = sorted(s["sessions"].items(), key=lambda kv: -kv[1].get("cost_usd_estimate", 0))[:5]
    for sid, v in rows:
        print("  %s  $%.2f  requests %d" % (sid[:12], v.get("cost_usd_estimate", 0), v["requests"]))
    if a.json:
        with open(a.json, "w", encoding="utf8") as f:
            json.dump(s, f, indent=1)
        print("wrote", a.json)
    return 0


def fmt(v):
    return "MISSING" if v is None else "%.4g" % v


def cmd_compare(a):
    b, c = (json.load(open(p, encoding="utf8")) for p in (a.before, a.after))

    def per_req_out(s):
        n = s["totals"].get("requests")
        return s["totals"]["out"] / n if n else None
    metrics = (("est. cost per request", lambda s: s.get("cost_per_request_estimate")),
               ("output tokens per request", per_req_out),
               ("cache hit share", lambda s: s.get("cache_hit_share")))
    first_pct = None
    for i, (label, get) in enumerate(metrics):
        x, y = get(b), get(c)
        pct = None if not x or y is None else 100 * (y - x) / x
        if i == 0:
            first_pct = pct
        print("%-27s before %-9s after %-9s change %s"
              % (label, fmt(x), fmt(y), "MISSING" if pct is None else "%+.1f%%" % pct))
    if a.goal_pct is not None:
        if first_pct is None:
            print("FLOOR: cannot judge, cost MISSING")
        else:
            print("FLOOR: cut %.0f%% of cost per request -> %s (%+.1f%%). The goal is to cut as much as possible: "
                  "%s Different workloads in the two windows explain part of any change; compare like with like."
                  % (a.goal_pct, "MET" if first_pct <= -a.goal_pct else "NOT MET", first_pct,
                     "floor reached, keep going while the guardrail holds." if first_pct <= -a.goal_pct else "not there yet."))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    r = sp.add_parser("report")
    r.add_argument("--root", default="~/.claude/projects")
    r.add_argument("--since")
    r.add_argument("--until")
    r.add_argument("--project", help="substring of the project folder name")
    r.add_argument("--prices")
    r.add_argument("--json")
    r.set_defaults(fn=cmd_report)
    c = sp.add_parser("compare")
    c.add_argument("before")
    c.add_argument("after")
    c.add_argument("--goal-pct", type=float)
    c.set_defaults(fn=cmd_compare)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
