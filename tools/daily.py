#!/usr/bin/env python3
"""Daily token benchmark: measure, compare with past days, review, publish. Stdlib only.

  python tools/daily.py                 # measure yesterday (local time) + backfill missing days, write docs/data, commit, push
  python tools/daily.py --no-push       # write files only
  python tools/daily.py --days 30       # how far back to backfill on the first run (default 30)

Publishes COUNTS and an estimated cost only: no message text, no project names, no session ids.
Output (all under docs/data/): days/YYYY-MM-DD.json, history.json, review.json.

Tags: measured = token counts from your transcripts; estimate = cost from declared prices (prices.json);
declared = the thresholds in RULES below (heuristics, not sourced). Missing data is written as MISSING, never filled.
"""
import argparse
import glob
import json
import os
import statistics
import subprocess
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(REPO, "skills", "token-budget", "scripts"))
import usage_report as ur  # noqa: E402
import agents as ag  # noqa: E402
import quality as ql  # noqa: E402
import tasks as tk  # noqa: E402
import addressable as ad  # noqa: E402

DATA = os.path.join(os.path.expanduser("~"), ".claude", "token-budget", "data")   # PRIVATE: per-day rows, dollars, the full review
PUBLIC = os.path.join(REPO, "docs", "data")                                       # the only thing published: summary.json
# declared thresholds (heuristics: tune them from your own history)
RULES = {"cost_up_pct": 20, "cache_floor": 0.85, "cache_drop_pts": 5, "sidechain_share": 0.5, "output_up_pct": 25, "min_prior_days": 3, "min_requests": 30, "error_up_rel_pct": 25, "error_up_abs_pts": 1.5, "saving_pct": 10, "f1_drop": 0.1, "firstpass_drop": 0.10, "min_followed": 10}
METRICS = ("cost_per_request_estimate", "cache_hit_share", "output_per_request", "tool_error_rate", "first_pass_lower", "cost_per_uncorrected_task")


def local_day(d):
    start = datetime.combine(d, datetime.min.time()).astimezone()
    return start, start + timedelta(days=1)


def record_for(d, reqs, prices, qual=None, tasks=None):
    rec = {"date": d.isoformat(), "tz": local_day(d)[0].strftime("%z")}
    if not reqs:
        rec["status"] = "MISSING"
        rec["reason"] = "no usage lines for this day (no work, or transcripts already deleted)"
        return rec
    s = ur.summarize(reqs, prices)
    t = s["totals"]
    n = t["requests"]
    rec.update({
        "status": "ok",
        "requests": int(n),
        "fresh_input": int(t["in"]), "cache_read": int(t["cr"]), "cache_write": int(t["cw"]), "output": int(t["out"]),
        "cache_hit_share": s["cache_hit_share"],
        "output_per_request": t["out"] / n,
        "sidechain_share": t["sidechain_requests"] / n,
        "unpriced_requests": int(t.get("unpriced_requests", 0)),
        "cost_usd_estimate": t.get("cost_usd_estimate", 0.0),
        "cost_per_request_estimate": s["cost_per_request_estimate"],
        "subagent_runs": len(ag.group_runs(reqs, prices)),
        "subagent_cost_share": (sum(ur.cost(r, prices) or 0 for r in reqs if r["agent"]) / s["totals"]["cost_usd_estimate"]) if s["totals"].get("cost_usd_estimate") else None,
        "tag": "measured: token counts; estimate: cost from declared list prices",
    })
    if qual:  # quality PROXIES (see quality.py): not precision
        n_t = qual["test_runs"]
        rec.update({"tool_calls": qual["tool_calls"], "tool_error_rate": qual["tool_error_rate"], "rework_ratio": qual["rework_ratio"],
                    "test_runs": n_t, "test_failure_rate": (qual["test_failures"] / n_t) if n_t else None, "interrupted": qual["interrupted"]})
    if tasks:  # per-task outcomes of the work actually done (tasks.py): first-pass precision proxy, no extra spend
        ts = tk.summarize(tasks)
        rec.update({"tasks": ts["tasks"], "tasks_followed": ts["followed"], "tasks_corrected": ts["corrected"], "tasks_reopened": ts["reopened"],
                    "first_pass_lower": ts["no_correction_lower"], "first_pass_upper": ts["no_correction_upper"],
                    "verified_rate": ts["verified_rate"], "retries_per_task": ts["retries_per_task"],
                    "cost_per_task": ts["cost_per_task"], "cost_per_uncorrected_task": ts["cost_per_uncorrected_task"],
                    "task_rows": task_rows(tasks)})
    return rec


def measure_range(first, last, root, prices, only):
    """One pass over the transcripts, then group by local day. only = set of ISO dates to build."""
    since = local_day(first)[0]
    until = local_day(last)[1]
    groups = {}
    for r in ur.iter_requests(root, since, until):
        groups.setdefault(r["ts"].astimezone().date().isoformat(), []).append(r)
    qual = ql.scan(root, since, until)
    by_day_tasks = {}
    for t in tk.collect(root, since, until):
        by_day_tasks.setdefault(tk.day_of(t), []).append(t)
    out = {}
    d = first
    while d <= last:
        if d.isoformat() in only:
            out[d.isoformat()] = record_for(d, groups.get(d.isoformat(), []), prices, qual.get(d.isoformat()), by_day_tasks.get(d.isoformat()))
        d += timedelta(days=1)
    return out


def load_days():
    out = {}
    for p in glob.glob(os.path.join(DATA, "days", "*.json")):
        with open(p, encoding="utf8") as f:
            d = json.load(f)
        out[d["date"]] = d
    return out


def pct(base, now):
    return None if not base or now is None else 100.0 * (now - base) / base


def benchmark(days, today):
    ok = [d for d in days if d["status"] == "ok"]
    prior = [d for d in ok if d["date"] < today["date"]]
    res = {"date": today["date"], "metrics": {}}
    if today["status"] != "ok":
        res["status"] = "MISSING"
        res["reason"] = "no usage measured for the day itself"
        return res
    if len(prior) < RULES["min_prior_days"]:
        res["status"] = "MISSING"
        res["reason"] = "need at least %d earlier days with data, have %d" % (RULES["min_prior_days"], len(prior))
        return res
    base = prior[:7]
    ref = prior[-7:]
    res["status"] = "ok"
    res["baseline_days"] = [d["date"] for d in base]
    res["reference_days"] = [d["date"] for d in ref]
    for m in METRICS:
        now = today.get(m)
        b = [d[m] for d in base if d.get(m) is not None]
        r = [d[m] for d in ref if d.get(m) is not None]
        bm, rm = (statistics.median(b) if b else None), (statistics.median(r) if r else None)
        res["metrics"][m] = {"today": now, "baseline_median": bm, "recent_median": rm,
                             "vs_baseline_pct": pct(bm, now), "vs_recent_pct": pct(rm, now)}
    res["requests_vs_recent_pct"] = pct(statistics.median([d["requests"] for d in ref]), today["requests"])
    return res


def review(today, bench):
    f = []

    def add(sev, key, msg):
        f.append({"severity": sev, "id": key, "finding": msg})

    if today["status"] != "ok":
        add("LOW", "no-data", "MISSING: no usage measured for %s. Nothing is inferred for this day." % today["date"])
        return f
    if today["unpriced_requests"]:
        add("MEDIUM", "unpriced", "%d requests used a model with no price in prices.json: cost is MISSING for them. Add the price (verify it first)." % today["unpriced_requests"])
    if bench["status"] != "ok":
        add("LOW", "no-history", "MISSING: " + bench["reason"] + ". Benchmarks start once there is history.")
    elif today["requests"] < RULES["min_requests"]:
        add("LOW", "small-sample", "Only %d requests today (declared minimum %d): per-request averages are noisy, so no cost or output finding is raised." % (today["requests"], RULES["min_requests"]))
    else:
        m = bench["metrics"]
        c = m["cost_per_request_estimate"]["vs_recent_pct"]
        if c is not None and c > RULES["cost_up_pct"]:
            add("HIGH", "cost-up", "Cost per request is %.0f%% above the recent median (declared threshold %d%%). Check the next three findings for the cause; workload mix may also explain it." % (c, RULES["cost_up_pct"]))
        ch = m["cache_hit_share"]
        if ch["today"] is not None and ch["recent_median"] is not None:
            drop = 100 * (ch["recent_median"] - ch["today"])
            if ch["today"] < RULES["cache_floor"] or drop > RULES["cache_drop_pts"]:
                add("HIGH" if drop > RULES["cache_drop_pts"] else "MEDIUM", "cache",
                    "Cache hit share %.1f%% (recent median %.1f%%). Look for cache breaks: system prompt or tools edited mid-session, idle gaps longer than the cache lifetime, many short fresh sessions." % (100 * ch["today"], 100 * ch["recent_median"]))
        e = m["tool_error_rate"]
        e_up = None
        if e["today"] is not None and e["recent_median"] is not None:
            e_up = (e["today"] - e["recent_median"]) * 100
            if e["recent_median"] and e_up > RULES["error_up_abs_pts"] and 100 * (e["today"] - e["recent_median"]) / e["recent_median"] > RULES["error_up_rel_pct"]:
                add("MEDIUM", "errors-up", "Tool error rate %.1f%% vs recent median %.1f%% (+%.1f pts). More failed calls usually means rework; check the failing tools." % (100 * e["today"], 100 * e["recent_median"], e_up))
                if c is not None and c < -RULES["saving_pct"]:
                    add("HIGH", "false-saving", "Cost per request fell %.0f%% but the tool error rate rose: this saving may not be real. Check precision before keeping the change." % -c)
        fp = m["first_pass_lower"]
        if today.get("tasks_followed", 0) >= RULES["min_followed"] and fp["today"] is not None and fp["recent_median"] is not None:
            drop = fp["recent_median"] - fp["today"]
            n_f = today["tasks_followed"]
            hi = tk.wilson(round(fp["today"] * n_f), n_f, z=2.58)[1]  # 99% interval: stricter, to avoid false alarms
            if drop > RULES["firstpass_drop"]:
                if hi is not None and hi < fp["recent_median"]:  # the whole 95% interval sits below the recent median: not just noise
                    add("HIGH", "first-pass-down", "First-pass rate fell to %.0f%% from a recent median of %.0f%% (%d tasks followed; 99%% interval tops out at %.0f%%, so this is unlikely to be noise). More of today's work needed a second go." % (100 * fp["today"], 100 * fp["recent_median"], n_f, 100 * hi))
                    if c is not None and c < -RULES["saving_pct"]:
                        add("HIGH", "false-saving", "Cost per request fell %.0f%% but first-pass precision also fell: the saving is probably paid for in rework." % -c)
                else:
                    add("LOW", "first-pass-noise", "First-pass rate is %.0f%% vs a recent median of %.0f%%, but with only %d tasks the 99%% interval reaches %.0f%%: within noise, not flagged as a drop." % (100 * fp["today"], 100 * fp["recent_median"], n_f, 100 * (hi or 0)))
        elif today.get("tasks_followed", 0) < RULES["min_followed"]:
            add("LOW", "few-tasks", "Only %d tasks with a follow-up today (declared minimum %d): first-pass numbers are noise, no precision finding raised." % (today.get("tasks_followed", 0), RULES["min_followed"]))
        cu = m["cost_per_uncorrected_task"]["vs_recent_pct"]
        if cu is not None and c is not None and c < -RULES["saving_pct"] and cu > RULES["saving_pct"]:
            add("MEDIUM", "task-cost-up", "Cost per request fell %.0f%% but cost per uncorrected task rose %.0f%%: more requests or more rework per finished task. The per-request saving did not reach the work." % (-c, cu))
        o = m["output_per_request"]["vs_recent_pct"]
        if o is not None and o > RULES["output_up_pct"]:
            add("MEDIUM", "output-up", "Output per request is %.0f%% above the recent median. Output tokens cost several times input: look for long replies, repeated file dumps, verbose reports." % o)
    if today["sidechain_share"] > RULES["sidechain_share"]:
        add("MEDIUM", "subagents", "%.0f%% of requests came from subagents (%s runs, %s of estimated cost). Run agents.py report to see which types, then agents.py suggest for a budget." % (100 * today["sidechain_share"], today.get("subagent_runs", "MISSING"), ("%.0f%%" % (100 * today["subagent_cost_share"])) if today.get("subagent_cost_share") is not None else "MISSING"))
    if not f:
        add("NIT", "none", "No rule fired today. The rules are heuristics with declared thresholds; this is not proof that nothing can be improved. Keep cutting while quality holds.")
    return f


def precision_history():
    """Known-answer benchmark runs saved by `precision.py run --out docs/data/precision/YYYY-MM-DD[-variant].json`."""
    out = []
    for p in sorted(glob.glob(os.path.join(DATA, "precision", "*.json"))):
        try:
            with open(p, encoding="utf8") as f:
                r = json.load(f)
        except (OSError, ValueError):
            continue
        out.append({"file": os.path.basename(p), "variant": r.get("variant"), "model": r.get("model"), "n_tasks": r.get("n_tasks"),
                    "set_f1": (r.get("set_tasks") or {}).get("f1"), "arith_accuracy": (r.get("arith_accuracy") or {}).get("value"),
                    "parse_failure_rate": r.get("parse_failure_rate"), "null_f1": r.get("null_baseline_all_ids_f1"), "cost_usd": r.get("cost_usd_total")})
    return out


def precision_findings(hist):
    f = []
    if not hist:  # optional instrument (costs tokens): its absence is not a finding; per-task precision is the daily measure
        return []
    last = hist[-1]
    if len(hist) >= 2 and None not in (last["set_f1"], hist[-2]["set_f1"]) and hist[-2]["set_f1"] - last["set_f1"] > RULES["f1_drop"]:
        f.append({"severity": "HIGH", "id": "precision-drop", "finding": "Set F1 fell from %.2f to %.2f between the last two precision runs (declared threshold %.2f). Treat recent token cuts as unproven." % (hist[-2]["set_f1"], last["set_f1"], RULES["f1_drop"])})
    if last["n_tasks"] is not None and last["n_tasks"] < 30:
        f.append({"severity": "LOW", "id": "precision-small", "finding": "Last precision run had only %d tasks: differences under ~0.1 F1 are noise." % last["n_tasks"]})
    return f


INSTALL_DAY = "2026-11-30"  # declared: the day the skill went live; that day is excluded from before/after
MIN_RATED = 30              # declared: rated items per period before a before/after change is believed


def acceptance(gold=None):
    """Aggregates of the owner's own ratings (1 / .75 / .5 / .25 / 0, NA excluded). No keys, no text: safe to publish."""
    gold = tk.load_gold() if gold is None else gold
    rows = [dict(r, day=r.get("day") or "unknown") for r in gold.values()]
    dated = [r for r in rows if len(r["day"]) == 10]
    before = [r for r in dated if r["day"] < INSTALL_DAY]
    after = [r for r in dated if r["day"] > INSTALL_DAY]
    out = {"note": "owner-rated acceptance of the AI's work, judged from the owner's next message; NA = says nothing about quality",
           "scale": "1 accepted | .75 minor issue | .5 partly | .25 mostly rejected | 0 rejected", "install_day": INSTALL_DAY,
           "all": tk.degrees(rows) if rows else None, "before": tk.degrees(before) if before else None,
           "after": tk.degrees(after) if after else None, "unknown_day": len(rows) - len(dated), "min_rated_per_period": MIN_RATED}
    if before and after:
        lo, hi = tk.cluster_diff_ci(before, after)
        sb = [r["score"] for r in before if r["score"] != "NA"]
        sa = [r["score"] for r in after if r["score"] != "NA"]
        if sb and sa and lo is not None:
            out["change_in_mean"] = {"value": sum(sa) / len(sa) - sum(sb) / len(sb), "ci95": [lo, hi], "method": "bootstrap over sessions"}
    return out


def acceptance_findings(acc):
    f = []
    a = acc["after"]
    n_after = a["rated"] if a else 0
    if n_after < MIN_RATED:
        f.append({"severity": "LOW", "id": "rate-more", "finding": "Only %d rated follow-ups since the skill went live (need about %d per period to see a change; about 100 for a +/-10 point interval). Run `tasks.py rate` and rate the next sample." % (n_after, MIN_RATED)})
    ch = acc.get("change_in_mean")
    if ch and n_after >= MIN_RATED and acc["before"] and acc["before"]["rated"] >= MIN_RATED:
        if ch["ci95"][1] < 0:
            f.append({"severity": "HIGH", "id": "acceptance-down", "finding": "Your rated acceptance fell by %.2f points (95%% interval %.2f to %.2f) since the skill went live. Treat the token cuts as costing quality." % (-ch["value"], -ch["ci95"][1], -ch["ci95"][0])})
        elif ch["ci95"][0] > 0:
            f.append({"severity": "NIT", "id": "acceptance-up", "finding": "Your rated acceptance rose by %.2f points (95%% interval %.2f to %.2f) since the skill went live." % (ch["value"], ch["ci95"][0], ch["ci95"][1])})
    return f


def _week(date_iso):
    d = datetime.strptime(date_iso, "%Y-%m-%d").date()
    return (d - timedelta(days=d.weekday())).isoformat()


def _boot_diff(after, before, seed=1, reps=2000):
    """95% interval of mean(after) - mean(before), resampling DAYS (days are the independent unit here)."""
    import random
    r = random.Random(seed)
    out = sorted(sum(r.choice(after) for _ in after) / len(after) - sum(r.choice(before) for _ in before) / len(before) for _ in range(reps))
    return out[int(0.025 * reps)], out[int(0.975 * reps) - 1]


def task_rows(tasks):
    """Compact private rows for the complexity-adjusted comparison: cost, prompt length, files edited, tests run. No text."""
    return [{"c": round(t["cost"], 4), "p": len(t["text"]), "f": len(t["files"]), "t": 1 if t["tests"] else 0} for t in tasks if t.get("cost", 0) > 0]


def _bin_f(n):
    return 0 if n == 0 else 1 if n <= 2 else 2 if n <= 6 else 3


def _bin_p(n):
    return 0 if n < 60 else 1 if n < 250 else 2


def _key(r):
    return (_bin_f(r["f"]), r["t"], _bin_p(r["p"]))


def complexity_adjusted(days, install_day=None, min_tasks=200, min_days=10, k_min=8, seed=1, reps=2000):
    """Cost of a task relative to what a task of the SAME observable complexity cost in the baseline (files edited, tests run, prompt size).
    Baseline tasks use leave-one-day-out expectations (no peeking); different tasks of similar complexity are compared, nothing is re-run, nothing is spent.
    Decision interval is 99% because the result is looked at every day (declared). Days are the independent unit."""
    import math
    import random
    import statistics
    install_day = install_day or INSTALL_DAY
    by_day = {d["date"]: [r for r in d.get("task_rows", []) if r["c"] > 0] for d in days if d.get("task_rows")}
    before = {k: v for k, v in by_day.items() if k < install_day and v}
    after = {k: v for k, v in by_day.items() if k > install_day and v}
    n0 = sum(len(v) for v in before.values())
    out = {"method": "log cost minus the baseline mean log cost of tasks in the same stratum (files edited, tests run, prompt size); leave-one-day-out for baseline tasks",
           "baseline_tasks": n0, "baseline_days": len(before), "after_tasks": sum(len(v) for v in after.values()), "after_days": len(after),
           "min_tasks_for_a_claim": min_tasks, "min_days_for_a_claim": min_days, "decision_interval": "99% (looked at daily)",
           "status": "insufficient", "text": ""}
    if n0 < 100 or len(before) < 7:
        out["text"] = "Not enough baseline tasks yet (%d tasks, %d days) for a complexity-adjusted comparison." % (n0, len(before))
        return out
    full, filec, glob_ = {}, {}, [0.0, 0]
    dayagg = {}
    for dday, rows in before.items():
        for r in rows:
            lc = math.log(r["c"])
            for table, key in ((full, _key(r)), (filec, _bin_f(r["f"]))):
                e = table.setdefault(key, [0.0, 0])
                e[0] += lc
                e[1] += 1
            glob_[0] += lc
            glob_[1] += 1
            da = dayagg.setdefault(dday, {"f": {}, "c": {}, "g": [0.0, 0]})
            for sub, key in (("f", _key(r)), ("c", _bin_f(r["f"]))):
                e = da[sub].setdefault(key, [0.0, 0])
                e[0] += lc
                e[1] += 1
            da["g"][0] += lc
            da["g"][1] += 1

    def expected(r, dday=None):
        for table, sub, key in ((full, "f", _key(r)), (filec, "c", _bin_f(r["f"]))):
            s, n = table.get(key, [0.0, 0])
            if dday is not None:
                ds, dn = dayagg[dday][sub].get(key, [0.0, 0])
                s, n = s - ds, n - dn
            if n >= k_min:
                return s / n
        s, n = glob_[0], glob_[1]
        if dday is not None:
            s, n = s - dayagg[dday]["g"][0], n - dayagg[dday]["g"][1]
        return s / n

    resid_b = {dday: [math.log(r["c"]) - expected(r, dday) for r in rows] for dday, rows in before.items()}
    resid_a = {dday: [math.log(r["c"]) - expected(r) for r in rows] for dday, rows in after.items()}
    flat_b = [x for v in resid_b.values() for x in v]
    raw_b = [math.log(r["c"]) for rows in before.values() for r in rows]
    sd_res, sd_raw = statistics.stdev(flat_b), statistics.stdev(raw_b)
    out["residual_sd_log"] = round(sd_res, 2)
    out["raw_sd_log"] = round(sd_raw, 2)
    out["explained_share_out_of_sample"] = round(1 - (sd_res / sd_raw) ** 2, 2)
    # intraclass correlation by day (for the design effect)
    k = len(resid_b)
    mu = statistics.mean(flat_b)
    ssb = sum(len(v) * (statistics.mean(v) - mu) ** 2 for v in resid_b.values()) / (k - 1)
    ssw = sum(sum((x - statistics.mean(v)) ** 2 for x in v) for v in resid_b.values()) / (n0 - k)
    m0 = (n0 - sum(len(v) ** 2 for v in resid_b.values()) / n0) / (k - 1)
    icc = max(0.0, (ssb - ssw) / (ssb + (m0 - 1) * ssw)) if (ssb + (m0 - 1) * ssw) else 0.0
    per_day = n0 / k
    deff = 1 + (per_day - 1) * icc
    out["tasks_per_day"] = round(per_day, 1)
    out["detectable_reduction_pct"] = {}
    for nd in (14, 30, 60, 90):
        se = sd_res * math.sqrt(deff) * math.sqrt(1 / n0 + 1 / (per_day * nd))
        out["detectable_reduction_pct"]["%d_days" % nd] = round(100 * (1 - math.exp(-2.8 * se)))
    out["detectable_reduction_pct"]["limit_with_this_baseline"] = round(100 * (1 - math.exp(-2.8 * sd_res * math.sqrt(deff) * math.sqrt(1 / n0))))
    if out["after_tasks"] < min_tasks or len(after) < min_days:
        out["text"] = ("No claim yet: %d tasks over %d days since the skill went live (need %d tasks and %d days). With the current baseline a cut of about "
                       "%d%% could be seen after 14 days, %d%% after 30, and no cut smaller than about %d%% however long we wait, because the baseline is small."
                       % (out["after_tasks"], len(after), min_tasks, min_days, out["detectable_reduction_pct"]["14_days"],
                          out["detectable_reduction_pct"]["30_days"], out["detectable_reduction_pct"]["limit_with_this_baseline"]))
        return out
    r = random.Random(seed)
    bd, ad = list(resid_b.values()), list(resid_a.values())
    diffs = []
    for _ in range(reps):
        pb = [bd[r.randrange(len(bd))] for _ in bd]
        pa = [ad[r.randrange(len(ad))] for _ in ad]
        diffs.append(sum(sum(v) for v in pa) / sum(len(v) for v in pa) - sum(sum(v) for v in pb) / sum(len(v) for v in pb))
    diffs.sort()
    d = sum(x for v in ad for x in v) / sum(len(v) for v in ad) - statistics.mean(flat_b)
    lo99, hi99 = diffs[int(0.005 * reps)], diffs[int(0.995 * reps) - 1]
    lo95, hi95 = diffs[int(0.025 * reps)], diffs[int(0.975 * reps) - 1]
    pct = lambda x: round(100 * (math.exp(x) - 1), 1)  # noqa: E731
    out.update({"change_pct": pct(d), "ci95_pct": [pct(lo95), pct(hi95)], "ci99_pct": [pct(lo99), pct(hi99)]})
    if hi99 < 0:
        out["status"], out["text"] = "lower", "Cost of a task, against tasks of the same complexity, is lower: %+.0f%% (99%% interval %+.0f%% to %+.0f%%)." % (pct(d), pct(lo99), pct(hi99))
    elif lo99 > 0:
        out["status"], out["text"] = "higher", "Cost of a task, against tasks of the same complexity, is higher: %+.0f%% (99%% interval %+.0f%% to %+.0f%%)." % (pct(d), pct(lo99), pct(hi99))
    else:
        out["status"], out["text"] = "no detectable change", "No detectable change in cost against tasks of the same complexity (%+.0f%%, 99%% interval %+.0f%% to %+.0f%%)." % (pct(d), pct(lo99), pct(hi99))
    return out


def refresh_addressable(root, since, path, force=False, max_age_days=7):
    """Weekly: price each lever against the baseline history (addressable.py). Returns the percentage-only public view."""
    import time
    if force or not os.path.exists(path) or (time.time() - os.path.getmtime(path)) > max_age_days * 86400:
        reqs = ur.iter_requests(root, since, None)
        if not reqs:
            return None
        res = ad.analyse(reqs, ur.load_prices(), ad.readonly_agents(root, since))
        write(path, res)
    with open(path, encoding="utf8") as f:
        return ad.public_view(json.load(f))


# Levers: what the skill actually pulls on. Cost per task is kept but flagged: the baseline is too noisy to judge a 30% saving with it.
LEVERS = [
    ("context_per_request", "Input context per request", lambda d: d["fresh_input"] + d["cache_read"] + d["cache_write"], lambda d: d["requests"], "lower is the aim"),
    ("output_per_request", "Output tokens per request", lambda d: d["output"], lambda d: d["requests"], "lower is the aim"),
    ("cache_hit_share", "Cache hit share", lambda d: d["cache_read"], lambda d: d["fresh_input"] + d["cache_read"] + d["cache_write"], "higher is the aim"),
    ("subagent_cost_share", "Subagent share of cost", lambda d: d["cost_usd_estimate"] * (d.get("subagent_cost_share") or 0), lambda d: d["cost_usd_estimate"], "lower is the aim"),
    ("cost_per_task", "Cost per task (estimate)", lambda d: d["cost_usd_estimate"], lambda d: d["tasks"], "lower is the aim"),
]


def _day_values(rows, num, den):
    return [num(d) / den(d) for d in rows if den(d)]


def _pooled(rows, num, den):
    m = sum(den(d) for d in rows)
    return sum(num(d) for d in rows) / m if m else None


def _cv_and_detectable(vals, k=14):
    import math
    import statistics
    if len(vals) < 3 or statistics.mean(vals) == 0:
        return None, None
    cv = statistics.stdev(vals) / abs(statistics.mean(vals))
    return cv, 100 * 2.8 * cv * math.sqrt(1 / len(vals) + 1 / k)  # 80% power, 95% two-sided, normal approximation


def build_summary(days, acc, install_day=None, min_days=14, adj=None, addr=None):
    """The ONLY thing published: indexes against the baseline (baseline = 100), weekly, no dollars, no per-day rows, an honest verdict,
    and for every metric the smallest change the baseline noise would let us detect."""
    install_day = install_day or INSTALL_DAY
    ok = [d for d in days if d["status"] == "ok" and d.get("tasks") and d.get("requests")]
    before = [d for d in ok if d["date"] < install_day]
    after = [d for d in ok if d["date"] > install_day]
    metrics = []
    for key, label, num, den, aim in LEVERS:
        base = _pooled(before, num, den)
        vals = _day_values(before, num, den)
        cv, det = _cv_and_detectable(vals, min_days)
        m = {"key": key, "label": label, "aim": aim, "baseline_days": len(vals),
             "day_to_day_variability_cv": round(cv, 2) if cv is not None else None,
             "smallest_change_detectable_in_14_days_pct": round(det) if det is not None else None,
             "usable_to_judge_a_30pct_change": bool(det is not None and det <= 30), "series": [], "change_pct": None, "change_ci95_pct": None, "status": "baseline only"}
        for wk in sorted({_week(d["date"]) for d in ok})[-12:]:
            rows = [d for d in ok if _week(d["date"]) == wk]
            v = _pooled(rows, num, den)
            m["series"].append({"week": wk, "days": len(rows), "index": round(100 * v / base, 1) if v is not None and base else None})
        if base and len(after) >= min_days and len(vals) >= 7:
            av = _day_values(after, num, den)
            lo, hi = _boot_diff(av, vals)
            mb = sum(vals) / len(vals)
            m["change_pct"] = round(100 * (_pooled(after, num, den) / base - 1), 1)
            m["change_ci95_pct"] = [round(100 * lo / mb, 1), round(100 * hi / mb, 1)]
            if m["change_ci95_pct"][1] < 0:
                m["status"] = "lower"
            elif m["change_ci95_pct"][0] > 0:
                m["status"] = "higher"
            else:
                m["status"] = "no detectable change"
        metrics.append(m)
    usable = [m["label"] for m in metrics if m["usable_to_judge_a_30pct_change"]]
    unusable = [m["label"] for m in metrics if not m["usable_to_judge_a_30pct_change"] and m["smallest_change_detectable_in_14_days_pct"] is not None]
    verdict = {"status": "insufficient", "needed": "at least %d days with data after the install day (excluded) and %d rated follow-ups after it" % (min_days, MIN_RATED)}
    if len(before) < 7:
        verdict["text"] = "Not enough baseline yet (%d days with data, 7 needed). No claim is made." % len(before)
    elif len(after) < min_days:
        verdict["text"] = "No claim yet: %d of %d days with data since the skill went live. This is a baseline, not a result." % (len(after), min_days)
    else:
        moved = [m for m in metrics if m["status"] in ("lower", "higher")]
        verdict["status"] = "measured"
        verdict["text"] = "; ".join("%s %s (%+.0f%%)" % (m["label"], m["status"], m["change_pct"]) for m in moved) or "No metric moved beyond what the baseline noise allows."
    if adj and adj.get("status") in ("lower", "higher", "no detectable change"):
        verdict["status"] = "measured"
        verdict["text"] = adj["text"] + " " + verdict.get("text", "")
    verdict["measurement_limits"] = ("Usable to judge a 30%% change in 14 days: %s. Too noisy for that (the baseline varies too much day to day): %s."
                                     % (", ".join(usable) or "none", ", ".join(unusable) or "none"))
    return {
        "note": "Indexes against the owner's own baseline (baseline = 100). No dollars, no per-day rows. Observational: not a controlled test; days are the unit.",
        "install_day": install_day,
        "baseline": {"days": len(before), "first": before[0]["date"] if before else None, "last": before[-1]["date"] if before else None},
        "after": {"days": len(after)},
        "metrics": metrics, "complexity_adjusted": adj, "addressable": addr,
        "acceptance": {"scale": "1 accepted, .75 minor issue, .5 partly, .25 mostly rejected, 0 rejected (rated by the owner)",
                       "before": _brief(acc.get("before")) if acc else None, "after": _brief(acc.get("after")) if acc else None, "pooled": _brief(acc.get("all")) if acc else None},
        "verdict": verdict,
        "caution": "Cost uses declared list prices and is an estimate, not a bill. A lever moving is not proof of a saving; the saving is judged only where the noise allows.",
    }


def _brief(d):
    if not d or not d.get("rated"):
        return None
    return {"rated": d["rated"], "mean": round(d["mean_score"], 2), "ci95": [round(d["mean_ci95"][0], 2), round(d["mean_ci95"][1], 2)]}


def write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf8", newline="\n") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
        fh.write("\n")


def git(*args):
    return subprocess.run(["git", "-C", REPO] + list(args), capture_output=True, text=True)


def publish(date):
    git("add", "docs/data")  # PUBLIC only: summary.json (indexes, weekly); private rows never leave ~/.claude/token-budget/data
    if git("diff", "--cached", "--quiet").returncode == 0:
        print("nothing new to publish")
        return 0
    r = git("commit", "-m", "Daily token benchmark %s\n\nCo-Authored-By: Claude Sonnet 5.5 <noreply@anthropic.com>" % date)
    if r.returncode:
        print("commit failed:", r.stderr.strip())
        return 1
    r = git("push")
    if r.returncode:
        print("push failed (results are committed locally):", r.stderr.strip())
        return 1
    print("published", date)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="~/.claude/projects")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--date", help="measure this local day (YYYY-MM-DD) instead of yesterday")
    ap.add_argument("--no-push", action="store_true")
    ap.add_argument("--rebuild", action="store_true", help="re-measure every day still present in the transcripts (keeps older records for days whose transcripts are gone)")
    a = ap.parse_args(argv)
    root = os.path.expanduser(a.root)
    prices = ur.load_prices()
    target = datetime.strptime(a.date, "%Y-%m-%d").date() if a.date else datetime.now().astimezone().date() - timedelta(days=1)
    have = load_days()
    first = target - timedelta(days=a.days)
    want = set()
    d = first
    while d <= target:  # fill gaps; MISSING days are recorded too so they are not rescanned forever
        if d.isoformat() not in have or d == target or a.rebuild:
            want.add(d.isoformat())
        d += timedelta(days=1)
    for key, rec in measure_range(first, target, root, prices, want).items():
        if rec["status"] != "ok" and have.get(key, {}).get("status") == "ok":
            continue  # transcripts for that day are gone: keep the record we already have
        write(os.path.join(DATA, "days", key + ".json"), rec)
        have[key] = rec
    days = [have[k] for k in sorted(have)]
    today = have[target.isoformat()]
    subject = today
    if today["status"] != "ok":  # yesterday had no work: review the latest day that has data, and say so
        okd = [x for x in days if x["status"] == "ok"]
        subject = okd[-1] if okd else today
    bench = benchmark(days, subject)
    findings = review(subject, bench)
    phist = precision_history()
    findings += precision_findings(phist)
    for x in findings:  # the keyword screen is a weak signal: say so wherever it drives a finding
        if x["id"] in ("first-pass-down", "first-pass-noise", "false-saving", "task-cost-up"):
            x["finding"] += " (Keyword screen: against the owner's ratings it caught about 1 in 5 rejections on a small sample, so trust acceptance.json over this number.)"
    acc = acceptance()
    if acc["all"]:
        findings += acceptance_findings(acc)
        write(os.path.join(DATA, "acceptance.json"), acc)
    if subject is not today:
        findings.insert(0, {"severity": "LOW", "id": "no-data", "finding": "MISSING: no usage measured for %s. Reviewing the latest day with data (%s) instead." % (today["date"], subject["date"])})
    write(os.path.join(DATA, "history.json"), {
        "note": "counts and estimated cost only; cost uses declared list prices, not your bill",
        "days": [{k: v for k, v in x.items() if k not in ("tag", "task_rows")} for x in days]})
    write(os.path.join(DATA, "precision.json"), {"note": "known-answer benchmark runs; quality proxies in history.json are NOT precision", "runs": phist})
    adj = complexity_adjusted(days)
    addr = refresh_addressable(root, datetime.combine(first, datetime.min.time()).astimezone(), os.path.join(DATA, "addressable.json"), force=a.rebuild)
    write(os.path.join(PUBLIC, "summary.json"), build_summary(days, acc, adj=adj, addr=addr))
    write(os.path.join(DATA, "review.json"), {"date": subject["date"], "measured_day": today["date"], "benchmark": bench, "findings": findings, "rules_declared": RULES})
    print("day", today["date"], today["status"], "| reviewed", subject["date"], "| benchmark", bench["status"])
    for x in findings:
        print("  [%s] %s" % (x["severity"], x["finding"]))
    return 0 if a.no_push else publish(today["date"])


if __name__ == "__main__":
    sys.exit(main())
