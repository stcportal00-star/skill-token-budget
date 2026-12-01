#!/usr/bin/env python3
"""Precision of the work you ACTUALLY do, from your own transcripts: no extra model calls, no extra spend.

  python tasks.py report --since 2026-11-01 [--json out.json]
  python tasks.py audit  --since 2026-11-01 --n 24 [--seed 1] [--grade labels.json]

A TASK = one real message from you plus everything the agent did until your next real message.
Per task (measured, counted from the transcript; message text is read locally for a keyword check and never stored or published):
  cost, requests            main thread + subagents, attributed by time inside the session
  tool_errors, retries      failed tool calls; the same command run again after it failed
  edits, rework             files changed; edits to a file already changed in this task
  verified                  for tasks with edits: the last test run after the last edit passed (None = no test run)
  outcome of the NEXT message of yours:
     corrected   it contains a clear correction cue (declared multilingual lexicon below) or a user-interrupt marker
     reopened    it opens with a repair verb (fix, arregla, correggi...): may be a new job or a re-open, kept separate
     continued   neither
     none        the task was the last one in its session (no follow-up, so no signal)
Headline numbers (per day, with a Wilson 95% interval for the rate):
  first-pass range     lower = continued / followed; upper = (continued + reopened) / followed. Truth lies between.
                       The closest thing to first-pass precision in real work; Wilson 95% intervals included.
  verified_rate        verified edit-tasks that passed / edit-tasks that ran tests
  cost_per_uncorrected_task   total cost / continued tasks   <- tokens and precision in ONE number
LIMITS (read them): no correction is not proof of correctness, and a correction cue can be a false alarm ("No, go ahead").
The lexicon is a declared heuristic: run `audit` and grade a sample to learn how often it is wrong.
"""
import argparse
import bisect
import json
import math
import os
import random
import re
import sys
from collections import defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import usage_report as ur  # noqa: E402
import quality as ql  # noqa: E402

# declared lexicon: lower-case regexes on the first 240 characters of your next message (EN / ES / IT)
CUES = [
    r"^\s*(no|nope|wrong|incorrect|incorrecto|mal|sbagliato|errato)\b[\s,.:;!]",
    r"\b(that'?s|that is|it'?s|it is) (wrong|incorrect|not right|not what)",
    r"not what i (asked|wanted|meant|said)", r"\b(i|i've) (asked|said|told) you\b", r"you (missed|forgot|didn'?t|ignored)",
    r"\b(doesn'?t|does not|didn'?t|did not) work\b", r"\bstill (broken|failing|fails|not|doesn'?t|wrong)\b", r"\b(try again|redo|revert|undo)\b",
    r"no es lo que", r"\bno funciona\b", r"\bsigue (sin|fallando|mal|igual)\b", r"\b(te olvidaste|olvidaste|te pedí|te dije|te pedi)\b",
    r"\b(está|esta) mal\b", r"\b(revierte|deshaz|rehaz)\b",
    r"non è (quello|corretto)|non e (quello|corretto)", r"\bnon funziona\b", r"\bancora (non|errore|rotto|sbagliat)",
    r"\b(hai dimenticato|ti sei dimenticato|ti ho chiesto|ti avevo detto)\b", r"\b(è|e) sbagliato\b", r"\b(annulla|ripristina|rifai)\b",
]
CUE_RE = [re.compile(c) for c in CUES]
# soft cue: the next message opens with a repair verb. It may be a new job or a re-open, so it is reported separately.
REOPEN_RE = re.compile(r"^\s*(yes,?\s+)?(fix|repair|redo|rework|arregla|corrige|repara|rehaz|correggi|sistema|risolvi|rifai)\b")
MACHINE = re.compile(r"^\s*([<\[]|this session is being continued)", re.I)  # system tags, hand-backs, context summaries
INTERRUPT = "[Request interrupted by user"


def human_text(d):
    """Text of a real human message, or None for tool results, meta lines and machine notices."""
    if d.get("type") != "user" or d.get("isSidechain") or d.get("isMeta"):
        return None
    ct = (d.get("message") or {}).get("content")
    if isinstance(ct, list):
        if any(isinstance(b, dict) and b.get("type") == "tool_result" for b in ct):
            return None
        ct = " ".join(b.get("text", "") for b in ct if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(ct, str) or not ct.strip():
        return None
    if ct.lstrip().startswith(INTERRUPT):
        return INTERRUPT
    return None if MACHINE.match(ct) else ct


def is_correction(text):
    if text == INTERRUPT:
        return True
    t = text[:240].lower()
    return any(r.search(t) for r in CUE_RE)


def wilson(k, n, z=1.96):
    if not n:
        return None, None
    p = k / n
    den = 1 + z * z / n
    c = (p + z * z / (2 * n)) / den
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return max(0.0, c - h), min(1.0, c + h)


def scan_session(path, since, until):
    """Tasks of one main transcript, in order. Texts stay in memory only for the labelling step."""
    tasks = []
    cur = None
    uses = {}
    seen_use = set()
    with open(path, encoding="utf8", errors="replace") as fh:
        for line in fh:
            if '"type":"user"' not in line and '"type":"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            ts = ql.parse_ts(d.get("timestamp"))
            if ts is None:
                continue
            txt = human_text(d)
            if txt is not None:
                if cur is not None:
                    cur["next_text"] = txt
                    cur["end"] = ts
                cur = {"start": ts, "end": None, "session": d.get("sessionId") or os.path.basename(path), "text": txt,
                       "tool_calls": 0, "tool_errors": 0, "retries": 0, "edits": 0, "rework": 0, "tests": [], "failed_cmds": set(),
                       "files": set(), "interrupted": txt == INTERRUPT, "last_edit_idx": -1, "n_events": 0, "next_text": None, "last_assistant": ""}
                tasks.append(cur)
                uses = {}
                continue
            if cur is None:
                continue
            m = d.get("message")
            if not isinstance(m, dict) or not isinstance(m.get("content"), list):
                continue
            for b in m["content"]:
                if not isinstance(b, dict):
                    continue
                if b.get("type") == "text" and d.get("type") == "assistant" and b.get("text", "").strip():
                    cur["last_assistant"] = b["text"].strip()[:600]
                if b.get("type") == "tool_use" and d.get("type") == "assistant" and b.get("id") not in seen_use:
                    seen_use.add(b.get("id"))
                    inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                    cmd = inp.get("command") if b.get("name") in ("Bash", "PowerShell") else None
                    uses[b.get("id")] = (b.get("name"), inp.get("file_path") or inp.get("notebook_path"), cmd if isinstance(cmd, str) else None)
                elif b.get("type") == "tool_result" and d.get("type") == "user" and b.get("tool_use_id") in uses:
                    name, fpath, cmd = uses[b["tool_use_id"]]
                    err = bool(b.get("is_error"))
                    cur["tool_calls"] += 1
                    cur["tool_errors"] += err
                    cur["n_events"] += 1
                    tur = d.get("toolUseResult")
                    if isinstance(tur, dict) and tur.get("interrupted"):
                        cur["interrupted"] = True
                    if cmd is not None:
                        key = cmd.strip()[:300]
                        if key in cur["failed_cmds"]:
                            cur["retries"] += 1
                        if err:
                            cur["failed_cmds"].add(key)
                        if ql.TEST_CMD.search(cmd):
                            cur["tests"].append((cur["n_events"], not err))
                    if name in ql.EDIT_TOOLS and fpath and not err:
                        cur["edits"] += 1
                        if fpath in cur["files"]:
                            cur["rework"] += 1
                        cur["files"].add(fpath)
                        cur["last_edit_idx"] = cur["n_events"]
    return tasks


def collect(root, since, until):
    """All tasks in the window with cost attached and an outcome label."""
    reqs = ur.iter_requests(root, since, None)
    prices = ur.load_prices(None)
    by_sess = defaultdict(list)
    for r in reqs:
        c = ur.cost(r, prices)
        by_sess[r["session"]].append((r["ts"], c or 0.0, 1))
    for v in by_sess.values():
        v.sort(key=lambda x: x[0])
    out = []
    import glob
    for path in glob.glob(os.path.join(root, "*", "*.jsonl")):  # main transcripts only (subagents live one level deeper)
        try:
            ts_list = scan_session(path, since, until)
        except OSError:
            continue
        for i, t in enumerate(ts_list):
            if (since and t["start"] < since) or (until and t["start"] >= until):
                continue
            end = t["end"]
            seq = by_sess.get(t["session"], [])
            lo = bisect.bisect_left(seq, (t["start"],))
            hi = bisect.bisect_left(seq, (end,)) if end else len(seq)
            win = seq[lo:hi]
            t["cost"] = sum(x[1] for x in win)
            t["requests"] = len(win)
            nt = t["next_text"]
            t["followup"] = ("none" if nt is None else "corrected" if is_correction(nt)
                             else "reopened" if REOPEN_RE.search(nt[:120].lower()) else "continued")
            if t["edits"] and t["tests"]:
                after = [ok for idx, ok in t["tests"] if idx > t["last_edit_idx"]]
                t["verified"] = (after[-1] if after else False)
            else:
                t["verified"] = None
            out.append(t)
    return out


def day_of(t):
    return t["start"].astimezone().date().isoformat()


def summarize(tasks):
    n = len(tasks)
    fol = [t for t in tasks if t["followup"] != "none"]
    cont = [t for t in fol if t["followup"] == "continued"]
    strict = [t for t in fol if t["followup"] != "corrected"]  # only clear corrections count against
    lo, hi = wilson(len(cont), len(fol))
    slo, shi = wilson(len(strict), len(fol))
    et = [t for t in tasks if t["verified"] is not None]
    cost = sum(t["cost"] for t in tasks)
    return {
        "tasks": n, "followed": len(fol), "corrected": len(fol) - len(strict), "reopened": len(strict) - len(cont),
        # the true first-pass rate lies between the two: clear corrections only (upper) and corrections + repair-verb reopenings (lower)
        "no_correction_upper": (len(strict) / len(fol)) if fol else None, "no_correction_upper_ci95": [slo, shi],
        "no_correction_lower": (len(cont) / len(fol)) if fol else None, "no_correction_lower_ci95": [lo, hi],
        "edit_tasks_with_tests": len(et), "verified_rate": (sum(1 for t in et if t["verified"]) / len(et)) if et else None,
        "retries_per_task": (sum(t["retries"] for t in tasks) / n) if n else None,
        "cost_per_task": (cost / n) if n else None,
        "cost_per_uncorrected_task": (sum(t["cost"] for t in fol) / len(cont)) if cont else None,
    }


def cmd_report(a):
    since = datetime.strptime(a.since, "%Y-%m-%d").astimezone()
    tasks = collect(os.path.expanduser(a.root), since, None)
    if not tasks:
        print("MISSING: no tasks found in this window.")
        return 2
    by = defaultdict(list)
    for t in tasks:
        by[day_of(t)].append(t)
    res = {d: summarize(v) for d, v in sorted(by.items())}
    def rng(s):
        if s["no_correction_lower"] is None:
            return "MISSING"
        return "%.0f-%.0f%%" % (100 * s["no_correction_lower"], 100 * s["no_correction_upper"])
    print("%-11s %5s %6s %10s %7s %9s %9s" % ("day", "tasks", "follow", "first-pass", "reopen", "verified", "$/uncorr"))
    for d, s in res.items():
        print("%-11s %5d %6d %10s %7d %9s %9s" % (
            d, s["tasks"], s["followed"], rng(s), s["reopened"],
            "MISSING" if s["verified_rate"] is None else "%.0f%%" % (100 * s["verified_rate"]),
            "MISSING" if s["cost_per_uncorrected_task"] is None else "$%.2f" % s["cost_per_uncorrected_task"]))
    allp = summarize(tasks)
    print("ALL: %d tasks, %d with a follow-up; first-pass between %.0f%% (95%% CI %.0f-%.0f) and %.0f%% (95%% CI %.0f-%.0f). "
          "Truth lies in the range; absence of a complaint is not proof of correctness." % (
              allp["tasks"], allp["followed"], 100 * allp["no_correction_lower"], 100 * allp["no_correction_lower_ci95"][0], 100 * allp["no_correction_lower_ci95"][1],
              100 * allp["no_correction_upper"], 100 * allp["no_correction_upper_ci95"][0], 100 * allp["no_correction_upper_ci95"][1]))
    if a.json:
        with open(a.json, "w", encoding="utf8") as f:
            json.dump({"tag": "measured: counts; label = declared keyword heuristic", "days": res, "all": allp}, f, indent=1)
    return 0


def cmd_audit(a):
    """Show a random sample of follow-up messages with the heuristic's label, so YOU can say where it is wrong.
    Prints your own message text locally (first 110 characters); nothing is saved or published."""
    since = datetime.strptime(a.since, "%Y-%m-%d").astimezone()
    tasks = [t for t in collect(os.path.expanduser(a.root), since, None) if t["followup"] != "none"]
    random.Random(a.seed).shuffle(tasks)
    sample = tasks[:a.n]
    if a.grade:
        truth = json.load(open(a.grade, encoding="utf8"))  # {"1": "corrected"|"continued", ...} by sample number
        tp = fp = fn = tn = 0
        for i, t in enumerate(sample, 1):
            g = truth.get(str(i))
            if g is None:
                continue
            pred = t["followup"] == "corrected"
            act = g == "corrected"
            tp += pred and act
            fp += pred and not act
            fn += (not pred) and act
            tn += (not pred) and (not act)
        print(json.dumps({"graded": tp + fp + fn + tn, "tp": tp, "fp": fp, "fn": fn, "tn": tn,
                          "cue_precision": tp / (tp + fp) if tp + fp else None, "cue_recall": tp / (tp + fn) if tp + fn else None}))
        return 0
    for i, t in enumerate(sample, 1):
        snippet = re.sub(r"\s+", " ", t["next_text"])[:110]
        print("%2d [%s] %s" % (i, t["followup"], snippet))
    print("Grade: write a JSON like {\"1\":\"continued\",\"2\":\"corrected\"} and run again with --grade file.json")
    return 0


# ---------------------------------------------------------------------------------------------------------------
# Human ratings (the gold standard). Private, local: ~/.claude/token-budget/gold.jsonl holds task keys and scores, no text.
# Scale (the owner's own rubric): 1 accepted as is | .75 good, minor issue | .5 partly right | .25 mostly rejected | 0 rejected | NA the
# next message says nothing about the quality of the previous work (new instruction, question, interruption).
LEVELS = (1.0, 0.75, 0.5, 0.25, 0.0)
GOLD = os.path.join(os.path.expanduser("~"), ".claude", "token-budget", "gold.jsonl")


def task_key(t):
    return "%s|%s" % (t["session"], t["start"].isoformat())


def load_gold(path=None):
    out = {}
    try:
        with open(path or GOLD, encoding="utf8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    out[r["key"]] = r
    except OSError:
        pass
    return out


def save_gold(rows, path=None):
    p = path or GOLD
    os.makedirs(os.path.dirname(p), exist_ok=True)
    cur = load_gold(p)
    for r in rows:
        cur[r["key"]] = r
    with open(p, "w", encoding="utf8", newline="\n") as f:
        for r in cur.values():
            f.write(json.dumps(r) + chr(10))


def parse_score(v):
    if isinstance(v, str) and v.strip().upper() == "NA":
        return "NA"
    x = float(v)
    if x not in LEVELS:
        raise ValueError("score must be one of %s or NA, got %r" % (LEVELS, v))
    return x


def cluster_of(r):
    """Tasks in one session are correlated, so a session is one cluster (Miller 2024: naive intervals are anti-conservative).
    Ratings that could not be traced to a session each count as their own cluster."""
    k = r["key"]
    return k if r.get("unkeyed") or "|" not in k else k.split("|")[0]


def _clusters(rows, f):
    g = {}
    for r in rows:
        if r["score"] != "NA":
            g.setdefault(cluster_of(r), []).append(f(r["score"]))
    return list(g.values())


def cluster_boot(rows, f=lambda x: x, seed=1, reps=2000):
    """95% interval of the mean of f(score) over rated rows, resampling whole sessions. Returns (lo, hi, n_clusters)."""
    cl = _clusters(rows, f)
    if not cl:
        return None, None, 0
    r = random.Random(seed)
    out = []
    for _ in range(reps):
        pick = [cl[r.randrange(len(cl))] for _ in cl]
        n = sum(len(c) for c in pick)
        out.append(sum(sum(c) for c in pick) / n)
    out.sort()
    return out[int(0.025 * reps)], out[int(0.975 * reps) - 1], len(cl)


def cluster_diff_ci(before, after, seed=1, reps=2000):
    """95% interval of mean(after) - mean(before), resampling sessions within each period (periods are different tasks: unpaired)."""
    cb, ca = _clusters(before, lambda x: x), _clusters(after, lambda x: x)
    if not cb or not ca:
        return None, None
    r = random.Random(seed)
    out = []
    for _ in range(reps):
        pb = [cb[r.randrange(len(cb))] for _ in cb]
        pa = [ca[r.randrange(len(ca))] for _ in ca]
        out.append(sum(sum(c) for c in pa) / sum(len(c) for c in pa) - sum(sum(c) for c in pb) / sum(len(c) for c in pb))
    out.sort()
    return out[int(0.025 * reps)], out[int(0.975 * reps) - 1]


def degrees(rows):
    """Acceptance statistics from rated tasks. NA is excluded from the denominator and reported separately."""
    sc = [r["score"] for r in rows if r["score"] != "NA"]
    na = len(rows) - len(sc)
    n = len(sc)
    dist = {str(l): sum(1 for x in sc if x == l) for l in LEVELS}
    lo, hi, ncl = cluster_boot(rows)
    fl, fh, _ = cluster_boot(rows, lambda x: 1.0 if x == 1.0 else 0.0)
    sl, sh, _ = cluster_boot(rows, lambda x: 1.0 if x <= 0.25 else 0.0)
    full = sum(1 for x in sc if x == 1.0)
    rej = sum(1 for x in sc if x < 1.0)
    strong = sum(1 for x in sc if x <= 0.25)
    return {"rated": n, "na": na, "na_share": (na / len(rows)) if rows else None, "distribution": dist, "clusters": ncl,
            "interval_method": "bootstrap over sessions (tasks in one session are not independent)",
            "mean_score": (sum(sc) / n) if n else None, "mean_ci95": [lo, hi],
            "full_acceptance_rate": (full / n) if n else None, "full_acceptance_ci95": [fl, fh],
            "not_fully_accepted_rate": (rej / n) if n else None,
            "mostly_rejected_rate": (strong / n) if n else None, "mostly_rejected_ci95": [sl, sh]}


def cmd_rate(a):
    """Draw a random sample of follow-ups for you to rate. Prints your own text locally; saves only keys."""
    since = datetime.strptime(a.since, "%Y-%m-%d").astimezone()
    gold = load_gold()
    tasks = [t for t in collect(os.path.expanduser(a.root), since, None) if t["followup"] != "none" and task_key(t) not in gold]
    random.Random(a.seed).shuffle(tasks)
    sample = tasks[:a.n]
    sheet = {str(i): task_key(t) for i, t in enumerate(sample, 1)}
    out = a.out or os.path.join(os.path.dirname(GOLD), "sheet-%s.json" % datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w", encoding="utf8") as f:
        json.dump(sheet, f)
    for i, t in enumerate(sample, 1):
        print("%2d  AI ended with: %s" % (i, re.sub(r"\s+", " ", t["last_assistant"])[:150] or "(no text)"))
        print("    you replied   : %s" % re.sub(r"\s+", " ", t["next_text"])[:150])
    print("Rate each: 1, .75, .5, .25, 0 or NA. Save a JSON like {\"1\":0.75,\"2\":\"NA\"}, then: tasks.py gold --sheet %s --ratings FILE" % out)
    return 0


def cmd_gold(a):
    sheet = json.load(open(a.sheet, encoding="utf8"))
    ratings = json.load(open(a.ratings, encoding="utf8"))
    rows = []
    for num, key in sheet.items():
        if num in ratings:
            rows.append({"key": key, "score": parse_score(ratings[num]), "day": key.split("|")[1][:10], "rated_at": datetime.now().isoformat(timespec="seconds")})
    save_gold(rows)
    print("saved %d ratings (%d not rated yet) to %s" % (len(rows), len(sheet) - len(rows), GOLD))
    return 0


def cmd_degrees(a):
    gold = load_gold()
    if not gold:
        print("MISSING: no ratings yet. Run `tasks.py rate` and rate the sample.")
        return 2
    rows = [dict(r, day=r.get("day") or r["key"].split("|")[1][:10]) for r in gold.values()]

    def show(label, rs):
        d = degrees(rs)
        if not d["rated"]:
            print("%-22s no rated items (%d NA)" % (label, d["na"]))
            return d
        print("%-22s n=%d rated (+%d NA)  mean %.2f (CI %.2f-%.2f)  fully accepted %.0f%% (CI %.0f-%.0f%%)  mostly rejected %.0f%%  dist %s" % (
            label, d["rated"], d["na"], d["mean_score"], d["mean_ci95"][0], d["mean_ci95"][1], 100 * d["full_acceptance_rate"],
            100 * d["full_acceptance_ci95"][0], 100 * d["full_acceptance_ci95"][1], 100 * d["mostly_rejected_rate"],
            "/".join("%s:%d" % (k, v) for k, v in d["distribution"].items())))
        return d
    allr = show("ALL", rows)
    if a.install_day:
        dated = [r for r in rows if re.match(r"\d{4}-\d{2}-\d{2}$", r["day"])]
        b = [r for r in dated if r["day"] < a.install_day]
        c = [r for r in dated if r["day"] > a.install_day]
        print("(install day %s excluded; %d rated items have an unknown day and are left out of the comparison)" % (a.install_day, len(rows) - len(dated)))
        db, dc = show("before the skill", b), show("after the skill", c)
        if db["rated"] and dc["rated"]:
            lo_d, hi_d = cluster_diff_ci(b, c)
            print("change in mean score: %+.2f (95%% CI %+.2f to %+.2f, sessions resampled). %s" % (dc["mean_score"] - db["mean_score"], lo_d, hi_d,
                  "Interval includes 0: no detectable change yet." if lo_d <= 0 <= hi_d else "Interval excludes 0."))
            if min(db["rated"], dc["rated"]) < 30:
                print("Small sample (under 30 rated per period): read as anecdote, keep rating.")
        else:
            print("Not enough rated items in both periods to compare yet.")
    if a.json:
        json.dump(allr, open(a.json, "w", encoding="utf8"), indent=1)
    return 0


def cmd_calibrate(a):
    """How good is the automatic keyword label against your ratings? (rated items must still be in the transcripts)"""
    gold = load_gold()
    since = datetime.strptime(a.since, "%Y-%m-%d").astimezone()
    tasks = {task_key(t): t for t in collect(os.path.expanduser(a.root), since, None)}
    tp = fp = fn = tn = na_flag = 0
    for k, r in gold.items():
        t = tasks.get(k)
        if t is None:
            continue
        flagged = t["followup"] == "corrected"
        if r["score"] == "NA":
            na_flag += flagged
            continue
        rejected = r["score"] < 1.0
        tp += flagged and rejected
        fp += flagged and not rejected
        fn += (not flagged) and rejected
        tn += (not flagged) and (not rejected)
    out = {"rated_found": tp + fp + fn + tn, "tp": tp, "fp": fp, "fn": fn, "tn": tn, "flagged_but_NA": na_flag,
           "keyword_precision": tp / (tp + fp) if tp + fp else None, "keyword_recall": tp / (tp + fn) if tp + fn else None}
    print(json.dumps(out))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="~/.claude/projects")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("report"); r.add_argument("--since", required=True); r.add_argument("--json"); r.set_defaults(f=cmd_report)
    u = sub.add_parser("audit"); u.add_argument("--since", required=True); u.add_argument("--n", type=int, default=24)
    u.add_argument("--seed", type=int, default=1); u.add_argument("--grade"); u.set_defaults(f=cmd_audit)
    rt = sub.add_parser("rate"); rt.add_argument("--since", required=True); rt.add_argument("--n", type=int, default=24)
    rt.add_argument("--seed", type=int, default=1); rt.add_argument("--out"); rt.set_defaults(f=cmd_rate)
    g = sub.add_parser("gold"); g.add_argument("--sheet", required=True); g.add_argument("--ratings", required=True); g.set_defaults(f=cmd_gold)
    dg = sub.add_parser("degrees"); dg.add_argument("--install-day", help="YYYY-MM-DD the skill went live: compare days before vs days after (that day is excluded)")
    dg.add_argument("--json"); dg.set_defaults(f=cmd_degrees)
    cb = sub.add_parser("calibrate"); cb.add_argument("--since", required=True); cb.set_defaults(f=cmd_calibrate)
    a = ap.parse_args(argv)
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
