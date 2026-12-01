#!/usr/bin/env python3
"""Where could savings come from? Price each lever against your OWN past usage: free, offline, no model call. Stdlib only.

  python addressable.py --since 2026-10-30 [--json out.json] [--context-cap 150000] [--output-cut 20]

For every lever it asks: "if this lever had worked perfectly on the requests it applies to, how much of the total estimated cost would be gone?"
That is an UPPER BOUND from token accounting at list prices (prices.json), not a prediction: levers overlap (do not add them), quality is not
modelled, and the counterfactual keeps the other tokens unchanged. Its use is to decide WHICH levers can even reach your goal before spending
anything on testing them. Prints percentages of total estimated cost; dollars are for the local JSON only.

Levers (declared assumptions, change them with the flags):
  context_cap        requests whose context (fresh + cache read + cache write) exceeds --context-cap would instead have stayed at the cap
                     (compaction, restarting clean, handing verbose work to subagents); the input-side cost of the excess goes away
  cache_breaks       a cache break = a request that wrote at least 20k tokens while reading under half of the previous request's context in the
                     same thread; the re-written part would have been read at the cheap rate instead of written
  output_cut         output tokens cut by --output-cut percent (shorter replies; quality risk not modelled)
  readonly_routing   subagent runs that used only read tools (Read, Grep, Glob, WebFetch, WebSearch, LS) re-priced on the cheapest model in
                     prices.json with the same tokens (quality risk not modelled; real token counts differ by model)
"""
import argparse
import glob
import json
import os
import sys
from collections import defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import usage_report as ur  # noqa: E402

CAPS = (50000, 100000, 150000, 200000)  # sensitivity of the context lever
READ_ONLY = {"Read", "Grep", "Glob", "WebFetch", "WebSearch", "LS", "NotebookRead", "ToolSearch"}


def parts(r, p):
    """Cost components of one request at list prices. None if the model has no price."""
    if not p:
        return None
    w1 = min(r["cw1h"], r["cw"])
    w5 = r["cw"] - w1
    return {"fresh": r["in"] * p["in"] / 1e6, "cache_read": r["cr"] * p["in"] * p["cache_read_x"] / 1e6,
            "cache_write": (w5 * p["in"] * p["write_5m_x"] + w1 * p["in"] * p["write_1h_x"]) / 1e6, "output": r["out"] * p["out"] / 1e6}


def readonly_agents(root, since):
    """agentId -> True when the subagent used only read tools (False if any other tool; absent if it used none)."""
    res = {}
    for path in glob.glob(os.path.join(root, "**", "subagents", "agent-*.jsonl"), recursive=True):
        try:
            if datetime.fromtimestamp(os.path.getmtime(path)).astimezone() < since:
                continue
            fh = open(path, encoding="utf8", errors="replace")
        except OSError:
            continue
        aid = os.path.basename(path)[len("agent-"):-len(".jsonl")]
        with fh:
            for line in fh:
                if '"tool_use"' not in line:
                    continue
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                m = d.get("message")
                if d.get("type") == "assistant" and isinstance(m, dict) and isinstance(m.get("content"), list):
                    for b in m["content"]:
                        if isinstance(b, dict) and b.get("type") == "tool_use":
                            res[aid] = res.get(aid, True) and (b.get("name") in READ_ONLY)
    return res


def analyse(reqs, prices, ro_agents=None, context_cap=150000, output_cut=20.0):
    ro_agents = ro_agents or {}
    cheapest = min(prices, key=lambda k: prices[k]["in"] + prices[k]["out"]) if prices else None
    comp = defaultdict(float)
    save = defaultdict(float)
    unpriced = 0
    by_thread = defaultdict(list)
    for r in reqs:
        by_thread[(r["session"], r["agent"] or "main")].append(r)
    for thread in by_thread.values():
        thread.sort(key=lambda r: r["ts"])
        prev = None
        for r in thread:
            p = prices.get(r["model"])
            c = parts(r, p)
            if c is None:
                unpriced += 1
                prev = None
                continue
            for k, v in c.items():
                comp[k] += v
            ctx = r["in"] + r["cr"] + r["cw"]
            inp = c["fresh"] + c["cache_read"] + c["cache_write"]
            if ctx > context_cap:
                save["context_cap"] += inp * (1 - context_cap / ctx)
            for cap in CAPS:
                if ctx > cap:
                    save["cap_%dk" % (cap // 1000)] += inp * (1 - cap / ctx)
            if prev is not None and r["cw"] >= 20000 and r["cr"] < 0.5 * prev:
                lost = min(r["cw"], prev - r["cr"])
                save["cache_breaks"] += lost * p["in"] * (p["write_5m_x"] - p["cache_read_x"]) / 1e6
            prev = ctx
            save["output_cut"] += c["output"] * output_cut / 100.0
            if r["agent"] and ro_agents.get(r["agent"]) and cheapest and r["model"] != cheapest:
                cheap = parts(r, prices[cheapest])
                save["readonly_routing"] += max(0.0, sum(c.values()) - sum(cheap.values()))
    total = sum(comp.values())
    levers = {}
    for k in ("context_cap", "cache_breaks", "output_cut", "readonly_routing"):
        levers[k] = {"share_of_total_cost": (save[k] / total) if total else None, "usd_estimate": save[k]}
    sens = {("cap_%dk" % (c // 1000)): ((save["cap_%dk" % (c // 1000)] / total) if total else None) for c in CAPS}
    return {"context_cap_sensitivity_share": sens, "requests": len(reqs), "unpriced_requests": unpriced, "usd_total_estimate": total,
            "composition_share": {k: (v / total if total else None) for k, v in comp.items()},
            "levers": levers,
            "assumptions": {"context_cap_tokens": context_cap, "output_cut_percent": output_cut, "cheapest_model": cheapest,
                            "cache_break_rule": "wrote >= 20k tokens while reading < 50% of the previous request's context in the same thread",
                            "readonly_tools": sorted(READ_ONLY)},
            "readonly_agents_found": sum(1 for v in ro_agents.values() if v), "agents_scanned": len(ro_agents),
            "reading": "Upper bounds per lever at list prices; levers overlap, so they do not add. A lever under the goal alone cannot reach it alone."}


def public_view(a, goal_pct=30.0):
    """Percentages only: safe to publish. Which levers could reach the goal alone, and the cost composition."""
    return {"composition_share": {k: round(v, 3) for k, v in a["composition_share"].items() if v is not None},
            "levers_upper_bound_share": {k: round(v["share_of_total_cost"], 3) for k, v in a["levers"].items() if v["share_of_total_cost"] is not None},
            "context_cap_sensitivity_share": {k: round(v, 3) for k, v in a["context_cap_sensitivity_share"].items() if v is not None},
            "levers_that_could_reach_goal_alone": [k for k, v in a["levers"].items() if v["share_of_total_cost"] is not None and 100 * v["share_of_total_cost"] >= goal_pct],
            "goal_pct": goal_pct, "assumptions": a["assumptions"], "reading": a["reading"]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="~/.claude/projects")
    ap.add_argument("--since", required=True)
    ap.add_argument("--context-cap", type=int, default=150000)
    ap.add_argument("--output-cut", type=float, default=20.0)
    ap.add_argument("--goal", type=float, default=30.0)
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    root = os.path.expanduser(a.root)
    since = datetime.strptime(a.since, "%Y-%m-%d").astimezone()
    reqs = ur.iter_requests(root, since, None)
    if not reqs:
        print("MISSING: no usage in this window.")
        return 2
    res = analyse(reqs, ur.load_prices(None), readonly_agents(root, since), a.context_cap, a.output_cut)
    print("requests %d (unpriced %d)" % (res["requests"], res["unpriced_requests"]))
    print("where the estimated cost goes: " + ", ".join("%s %.0f%%" % (k.replace("_", " "), 100 * v) for k, v in sorted(res["composition_share"].items(), key=lambda kv: -kv[1])))
    print("upper bound per lever (share of total estimated cost; levers overlap, do not add):")
    for k, v in sorted(res["levers"].items(), key=lambda kv: -(kv[1]["share_of_total_cost"] or 0)):
        print("  %-18s %5.1f%%%s" % (k, 100 * (v["share_of_total_cost"] or 0), "   <- could reach the %.0f%% goal alone" % a.goal if 100 * (v["share_of_total_cost"] or 0) >= a.goal else ""))
    print("read-only subagent runs found: %d of %d scanned" % (res["readonly_agents_found"], res["agents_scanned"]))
    if a.json:
        with open(a.json, "w", encoding="utf8", newline="\n") as f:
            json.dump(res, f, indent=1, sort_keys=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
