#!/usr/bin/env python3
"""See and regulate subagent usage. Stdlib only. Prints counts and estimated cost, never message text.

  python agents.py report  --since 2026-11-01 [--json out.json]      who spends what, by agent type and run
  python agents.py suggest --since 2026-11-01 [--out policy.json]    derive a budget policy from YOUR history
  python agents.py check   --session SESSION_ID [--type Explore]     am I inside the budget? (for agents and hooks)
  python agents.py hook                                                reads a hook event on stdin, answers on stdout

Evidence: each subagent transcript line carries agentId; a sibling agent-<id>.meta.json holds agentType, spawnDepth,
finished (observed in real transcripts; the format is not officially documented, so a missing field is MISSING).
Cost = estimate from declared prices.json. Policy numbers are DERIVED from your own history (p90) or set by you.
"""
import argparse
import json
import os
import statistics
import sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import usage_report as ur  # noqa: E402

DEFAULT_POLICY = os.path.join(os.path.expanduser("~"), ".claude", "token-budget", "policy.json")
MIN_RUNS = 10  # declared: fewer runs than this give no derived limit


def meta_for(path):
    try:
        with open(path[:-len(".jsonl")] + ".meta.json", encoding="utf8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def group_runs(reqs, prices):
    """One record per subagent run: {agent, session, type, depth, finished, requests, out, tokens, cost}."""
    runs = {}
    for r in reqs:
        if not r["agent"]:
            continue
        x = runs.get(r["agent"])
        if x is None:
            m = meta_for(r["path"])
            x = runs[r["agent"]] = {"agent": r["agent"], "session": r["session"], "type": m.get("agentType", "MISSING"),
                                    "depth": m.get("spawnDepth"), "finished": m.get("finished"),
                                    "requests": 0, "out": 0, "tokens": 0, "cost": 0.0, "unpriced": 0}
        x["requests"] += 1
        x["out"] += r["out"]
        x["tokens"] += r["in"] + r["out"] + r["cr"] + r["cw"]
        c = ur.cost(r, prices)
        if c is None:
            x["unpriced"] += 1
        else:
            x["cost"] += c
    return list(runs.values())


def p90(v):
    v = sorted(v)
    return v[min(len(v) - 1, int(0.9 * len(v)))] if v else None


def summarize_types(runs, total_cost):
    by = defaultdict(list)
    for r in runs:
        by[r["type"]].append(r)
    out = {}
    for t, rs in by.items():
        costs = [r["cost"] for r in rs]
        out[t] = {"runs": len(rs), "cost": sum(costs), "median_cost": statistics.median(costs), "p90_cost": p90(costs),
                  "median_requests": statistics.median(r["requests"] for r in rs),
                  "median_out": statistics.median(r["out"] for r in rs),
                  "share_of_all_cost": (sum(costs) / total_cost) if total_cost else None,
                  "unfinished": sum(1 for r in rs if r["finished"] is False)}
    return out


def load(a):
    root = os.path.expanduser(a.root)
    since = ur.parse_ts(a.since + "T00:00:00+00:00") if getattr(a, "since", None) else None
    reqs = ur.iter_requests(root, since, None)
    return reqs, ur.load_prices(None)


def cmd_report(a):
    reqs, prices = load(a)
    if not reqs:
        print("MISSING: no usage found for this window.")
        return 2
    total = sum(c for c in (ur.cost(r, prices) for r in reqs) if c is not None)
    runs = group_runs(reqs, prices)
    if not runs:
        print("MISSING: no subagent runs (no agentId lines) in this window.")
        return 2
    side = sum(r["cost"] for r in runs)
    types = summarize_types(runs, total)
    print("subagent runs %d | est. cost $%.2f of $%.2f total (%.0f%%)" % (len(runs), side, total, 100 * side / total if total else 0))
    print("%-18s %6s %9s %9s %9s %8s %s" % ("type", "runs", "cost", "median", "p90", "req/run", "share"))
    for t, v in sorted(types.items(), key=lambda kv: -kv[1]["cost"]):
        print("%-18s %6d %9.2f %9.3f %9.3f %8.0f %5.1f%%" % (t, v["runs"], v["cost"], v["median_cost"], v["p90_cost"], v["median_requests"], 100 * (v["share_of_all_cost"] or 0)))
    top = sorted(runs, key=lambda r: -r["cost"])[:5]
    print("costliest runs:", ", ".join("%s %s $%.2f/%d req" % (r["type"], r["agent"][:8], r["cost"], r["requests"]) for r in top))
    if a.json:
        with open(a.json, "w", encoding="utf8") as f:
            json.dump({"tag": "measured: counts; estimate: cost", "total_cost_estimate": total, "types": types,
                       "runs": [{k: v for k, v in r.items() if k != "session"} for r in runs]}, f, indent=1)
        print("wrote", a.json)
    return 0


def derive_policy(runs):
    by = defaultdict(list)
    per_session = defaultdict(int)
    for r in runs:
        by[r["type"]].append(r["cost"])
        per_session[r["session"]] += 1
    pol = {"mode": "warn", "_tag": "derived: per-type limit = p90 of your own run cost (needs >= %d runs, else MISSING); edit freely." % MIN_RUNS,
           "max_runs_per_session": p90(list(per_session.values())) if len(per_session) >= MIN_RUNS else "MISSING",
           "max_cost_per_run_usd": {}}
    for t, v in by.items():
        pol["max_cost_per_run_usd"][t] = round(p90(v), 3) if len(v) >= MIN_RUNS else "MISSING"
    return pol


def cmd_suggest(a):
    reqs, prices = load(a)
    runs = group_runs(reqs, prices)
    if not runs:
        print("MISSING: no subagent runs to derive a policy from.")
        return 2
    pol = derive_policy(runs)
    txt = json.dumps(pol, indent=1)
    if a.out:
        with open(a.out, "w", encoding="utf8") as f:
            f.write(txt + "\n")
        print("wrote", a.out, "(mode warn: nothing is blocked until you set mode to block)")
    else:
        print(txt)
    return 0


def session_runs(session_dir, prices):
    """Runs of one session from its subagents folder."""
    sub = os.path.join(session_dir, "subagents")
    reqs = []
    if os.path.isdir(sub):
        reqs = [r for r in ur.iter_requests(sub, None, None)]
    return group_runs(reqs, prices)


def evaluate(runs, planned_type, policy):
    """Decide for a NEW subagent call. Returns dict(decision, reasons, facts). decision: allow | warn | deny."""
    reasons = []
    facts = {"runs_so_far": len(runs), "cost_so_far": round(sum(r["cost"] for r in runs), 3)}
    mx = policy.get("max_runs_per_session")
    if isinstance(mx, (int, float)) and len(runs) >= mx:
        reasons.append("session already launched %d subagents (limit %s)" % (len(runs), mx))
    cap = (policy.get("max_cost_per_run_usd") or {}).get(planned_type)
    facts["run_cap_usd"] = cap if isinstance(cap, (int, float)) else "MISSING"
    mxs = policy.get("max_session_subagent_cost_usd")
    if isinstance(mxs, (int, float)) and facts["cost_so_far"] >= mxs:
        reasons.append("subagent spend this session $%.2f reached $%s" % (facts["cost_so_far"], mxs))
    unfinished = [r for r in runs if r["finished"] is False]
    facts["unfinished"] = len(unfinished)
    mp = policy.get("max_parallel")
    if isinstance(mp, (int, float)) and len(unfinished) >= mp:
        reasons.append("%d subagents still running (limit %s)" % (len(unfinished), mp))
    mode = policy.get("mode", "warn")
    decision = "allow" if not reasons else ("deny" if mode == "block" else "warn")
    return {"decision": decision, "reasons": reasons, "facts": facts, "mode": mode}


def load_policy(path):
    try:
        with open(path or DEFAULT_POLICY, encoding="utf8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"mode": "warn", "_tag": "MISSING: no policy file; run `agents.py suggest --out`"}


def session_dir_from(a_session, root):
    for d in os.listdir(root):
        p = os.path.join(root, d, a_session)
        if os.path.isdir(p):
            return p
    return None


def cmd_check(a):
    root = os.path.expanduser(a.root)
    sd = session_dir_from(a.session, root)
    if not sd:
        print(json.dumps({"decision": "MISSING", "reason": "session folder not found"}))
        return 2
    res = evaluate(session_runs(sd, ur.load_prices(None)), a.type, load_policy(a.policy))
    print(json.dumps(res, indent=1))
    return 0 if res["decision"] != "deny" else 3


def run_cost(agent_file, prices):
    """Spend so far of one subagent run, from its own transcript file."""
    d = os.path.dirname(agent_file)
    reqs = ur.iter_requests(d, None, None)
    mine = [r for r in reqs if r["path"] == agent_file or os.path.samefile(r["path"], agent_file)]
    runs = group_runs(mine, prices)
    return runs[0] if runs else None


def run_cap(policy, atype):
    cap = (policy.get("max_cost_per_run_usd") or {}).get(atype)
    return cap if isinstance(cap, (int, float)) else None


def cmd_self(a):
    """For a running subagent: how much have I spent against my cap? Fail-soft: MISSING is reported, never guessed."""
    root = os.path.expanduser(a.root)
    sd = session_dir_from(a.session, root)
    f = os.path.join(sd, "subagents", "agent-%s.jsonl" % a.agent) if sd else None
    if not f or not os.path.isfile(f):
        print(json.dumps({"status": "MISSING", "reason": "agent transcript not found"}))
        return 2
    prices = ur.load_prices(None)
    r = run_cost(f, prices)
    if not r:
        print(json.dumps({"status": "MISSING", "reason": "no usage yet"}))
        return 2
    cap = run_cap(load_policy(a.policy), r["type"])
    out = {"status": "ok", "type": r["type"], "requests": r["requests"], "spent_usd_estimate": round(r["cost"], 3),
           "cap_usd": cap if cap is not None else "MISSING"}
    if cap:
        used = r["cost"] / cap
        out["used_share"] = round(used, 2)
        out["advice"] = ("OVER budget: stop, return what you have now with what is left undone." if used >= 1 else
                         "Near budget: finish the current step, then return a short result." if used >= 0.8 else "Within budget.")
    print(json.dumps(out))
    return 0


def say(event, **kw):
    print(json.dumps({"hookSpecificOutput": dict({"hookEventName": event}, **kw)}))


def ledger(entry):
    try:
        p = os.path.join(os.path.dirname(DEFAULT_POLICY), "ledger.jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "a", encoding="utf8") as f:
            f.write(json.dumps(entry) + chr(10))
    except OSError:
        pass


def handle_event(ev, a):
    name = ev.get("hook_event_name")
    policy = load_policy(a.policy)
    prices = ur.load_prices(None)
    tp = ev.get("transcript_path") or ""
    sd = tp[:-len(".jsonl")] if tp.endswith(".jsonl") else None
    me = os.path.abspath(__file__)
    py = sys.executable
    if name == "PreToolUse" and ev.get("tool_name") == "Agent":
        ti = ev.get("tool_input") or {}
        atype = ti.get("subagent_type") or "general-purpose"
        res = evaluate(session_runs(sd, prices) if sd else [], atype, policy)
        f = res["facts"]
        if res["decision"] == "deny":
            return say(name, permissionDecision="deny", permissionDecisionReason=(
                "Subagent budget (token-budget skill): " + "; ".join(res["reasons"]) + ". Do the work in the main thread, "
                "merge tasks into fewer agents, or ask the user to raise the limit in " + DEFAULT_POLICY + "."))
        note = "Subagent budget: %d runs and ~$%.2f so far this session." % (f["runs_so_far"], f["cost_so_far"])
        if res["decision"] == "warn":
            note += " WARNING: " + "; ".join(res["reasons"]) + ". Prefer fewer, narrower agents."
        note += " Give each agent one narrow task and ask for a short, bounded result."
        want = (policy.get("downshift_model") or {}).get(atype)
        if want and not ti.get("model"):
            new = dict(ti, model=want)
            return say(name, permissionDecision="allow", updatedInput=new, additionalContext=note + " Model set to %s by policy." % want)
        return say(name, additionalContext=note)
    if name == "SubagentStart":
        aid, atype = ev.get("agent_id"), ev.get("agent_type") or "general-purpose"
        cap = run_cap(policy, atype)
        msg = "Token budget for this run: %s. " % ("about $%.2f (estimate)" % cap if cap else "no cap set")
        msg += "Keep the task narrow and return a short result. To check your own spend: %s %s self --session %s --agent %s" % (
            py, me, ev.get("session_id"), aid)
        return say(name, additionalContext=msg)
    if name == "SubagentStop":
        f = ev.get("agent_transcript_path")
        r = run_cost(f, prices) if f and os.path.isfile(f) else None
        if r:
            cap = run_cap(policy, r["type"])
            ledger({"ts": ur.datetime.now().isoformat(timespec="seconds"), "type": r["type"], "requests": r["requests"],
                    "cost": round(r["cost"], 3), "cap": cap})
            if cap and r["cost"] > cap:
                return say(name, additionalContext="Subagent run cost ~$%.2f, above its $%.2f cap: next time use a narrower brief or do it in the main thread." % (r["cost"], cap))
    print("{}")


def cmd_hook(a):
    """Fail open: any problem here must never block the user's work."""
    try:
        ev = json.loads(sys.stdin.read() or "{}")
        handle_event(ev, a)
    except Exception as e:  # noqa: BLE001
        sys.stderr.write("token-budget hook ignored an error: %s%s" % (e, chr(10)))
        print("{}")
    return 0


def cmd_install(a):
    cmd = '"%s" "%s" hook' % (sys.executable, os.path.abspath(__file__))
    snip = {"hooks": {
        "PreToolUse": [{"matcher": "Agent", "hooks": [{"type": "command", "command": cmd, "timeout": 30}]}],
        "SubagentStart": [{"hooks": [{"type": "command", "command": cmd, "timeout": 30}]}],
        "SubagentStop": [{"hooks": [{"type": "command", "command": cmd, "timeout": 30}]}]}}
    print(json.dumps(snip, indent=1))
    print("# Merge this into ~/.claude/settings.json (hooks merge across levels). Nothing was changed by this command.", file=sys.stderr)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="~/.claude/projects")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report"); r.add_argument("--since"); r.add_argument("--json"); r.set_defaults(f=cmd_report)
    s = sub.add_parser("suggest"); s.add_argument("--since"); s.add_argument("--out"); s.set_defaults(f=cmd_suggest)
    c = sub.add_parser("check"); c.add_argument("--session", required=True); c.add_argument("--type", default="general-purpose")
    c.add_argument("--policy"); c.set_defaults(f=cmd_check)
    sf = sub.add_parser("self"); sf.add_argument("--session", required=True); sf.add_argument("--agent", required=True)
    sf.add_argument("--policy"); sf.set_defaults(f=cmd_self)
    sub.add_parser("install-hooks").set_defaults(f=cmd_install)
    h = sub.add_parser("hook"); h.add_argument("--policy"); h.set_defaults(f=cmd_hook)
    a = ap.parse_args(argv)
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
