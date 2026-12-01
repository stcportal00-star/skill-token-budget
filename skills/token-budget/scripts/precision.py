#!/usr/bin/env python3
"""Known-answer precision benchmark: does the model still get it right while you cut tokens? Stdlib only.

  python precision.py make  --seed 1 --out suite.json            synthetic tasks with known answers (no real data)
  python precision.py score --suite suite.json --answers a.json  score answers you got elsewhere (no model call, free)
  python precision.py run   --suite suite.json --model sonnet --max-budget-usd 0.5 --yes-spend --out result.json
                                                                 asks the model via `claude -p` (SPENDS tokens; needs --yes-spend)
  python precision.py compare before.json after.json             F1 / accuracy change, with sample-size wording

Task types (all generated from a seed, so results are reproducible and there is no answer key to memorise):
  filter  list the ids matching a condition in a record table      -> set precision / recall / F1
  needle  list reference codes hidden in filler text, skipping the ones marked void -> set precision / recall / F1
  arith   sum a column for one group                                -> exact-match accuracy
Each task size (number of records) is a context-length level, so you can see whether shorter or longer context changes precision.
Null baselines are reported (answer-everything F1, answer-nothing recall) so a score can be read against a trivial answerer.
Tags: measured = scores from this run; declared = suite design. A small suite gives anecdotes, not precision: see n in the output.
"""
import argparse
import json
import random
import re
import subprocess
import sys

SIZES = (20, 80, 200)
AREAS = ["North", "South", "East", "West", "Central"]
STATUS = ["open", "overdue", "resolved"]


def rid(r):
    return "C-%04d" % r.randint(0, 9999)


def make_filter(r, n, k):
    ids, rows = set(), []
    while len(ids) < n:
        ids.add(rid(r))
    ids = sorted(ids)
    r.shuffle(ids)
    for i in ids:
        rows.append((i, r.choice(AREAS), r.choice(STATUS), r.randint(50, 900)))
    thr = 500
    exp = sorted(i for i, _, s, amt in rows if s == "overdue" and amt >= thr)
    body = "\n".join("%s | %s | %s | %d" % x for x in rows)
    q = ("Records (id | area | status | amount):\n%s\n\nList the ids with status exactly 'overdue' AND amount >= %d. "
         'Answer with JSON only: {"ids": ["C-0001", ...]}.' % (body, thr))
    return {"id": "filter-%d-%d" % (n, k), "type": "filter", "size": n, "prompt": q, "expected": exp, "universe": n}


def make_needle(r, n, k):
    def code():
        return "REF-%s" % "".join(r.choice("0123456789ABCDEF") for _ in range(6))
    valid, void = set(), set()
    while len(valid) < max(3, n // 20):
        valid.add(code())
    while len(void) < max(2, n // 40):
        c = code()
        if c not in valid:
            void.add(c)
    words = "the field team reported that supplies were moved after the assessment and the route stayed open".split()
    paras = [" ".join(r.choice(words) for _ in range(14)) + "." for _ in range(n)]
    for c, tag in [(c, "") for c in sorted(valid)] + [(c, " - void") for c in sorted(void)]:
        j = r.randrange(len(paras))
        paras[j] = paras[j][:-1] + " (see %s%s)." % (c, tag)
    nl = chr(10)
    q = ("Text:" + nl + "%s" + nl + nl + "List every reference code of the form REF-XXXXXX that appears in the text and is NOT marked void. "
         'Answer with JSON only: {"ids": ["REF-AAAAAA", ...]}.') % nl.join(paras)
    return {"id": "needle-%d-%d" % (n, k), "type": "needle", "size": n, "prompt": q, "expected": sorted(valid), "universe": len(valid) + len(void)}


def make_arith(r, n, k):
    rows = [(rid(r), r.choice(AREAS), r.randint(10, 500)) for _ in range(n)]
    area = r.choice(AREAS)
    exp = sum(a for _, g, a in rows if g == area)
    body = "\n".join("%s | %s | %d" % x for x in rows)
    q = ("Records (id | area | amount):\n%s\n\nWhat is the total amount for area '%s'? Answer with JSON only: {\"total\": 123}." % (body, area))
    return {"id": "arith-%d-%d" % (n, k), "type": "arith", "size": n, "prompt": q, "expected": exp}


def cmd_make(a):
    r = random.Random(a.seed)
    tasks = []
    for n in SIZES:
        for k in range(a.repeats):
            for f in (make_filter, make_needle, make_arith):
                tasks.append(f(r, n, k))
    with open(a.out, "w", encoding="utf8") as fh:
        json.dump({"seed": a.seed, "tag": "declared: synthetic suite, no real data", "tasks": tasks}, fh, indent=1)
    print("wrote %d tasks to %s (seed %d)" % (len(tasks), a.out, a.seed))
    return 0


def parse_answer(text, kind):
    """Lenient: first JSON object in the text. Returns (value, ok)."""
    for m in re.finditer(r"\{.*?\}", text or "", re.S):
        try:
            d = json.loads(m.group(0))
        except ValueError:
            continue
        if kind == "arith" and isinstance(d.get("total"), (int, float)):
            return d["total"], True
        if kind != "arith" and isinstance(d.get("ids"), list):
            return {str(x) for x in d["ids"]}, True
    return None, False


def score_task(t, text):
    got, ok = parse_answer(text, t["type"])
    if not ok:
        return {"id": t["id"], "type": t["type"], "size": t["size"], "parsed": False, "tp": 0, "fp": 0, "fn": len(t["expected"]) if t["type"] != "arith" else 0, "exact": False}
    if t["type"] == "arith":
        return {"id": t["id"], "type": t["type"], "size": t["size"], "parsed": True, "exact": got == t["expected"], "tp": 0, "fp": 0, "fn": 0}
    exp = set(t["expected"])
    return {"id": t["id"], "type": t["type"], "size": t["size"], "parsed": True, "exact": got == exp,
            "tp": len(got & exp), "fp": len(got - exp), "fn": len(exp - got)}


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if (p is not None and r is not None) else None)
    return {"precision": p, "recall": r, "f1": f}


def null_f1(tasks):
    """F1 of a trivial answerer that returns every id/code present, void or not (exact: universe is counted when generating)."""
    tp = fp = fn = 0
    for t in tasks:
        if t["type"] == "arith":
            continue
        e = len(t["expected"])
        tp += e
        fp += max(0, t.get("universe", e) - e)
    return prf(tp, fp, fn)["f1"]


def aggregate(tasks, scores):
    out = {"n_tasks": len(scores), "by_type": {}, "by_size": {}}
    sets = [s for s in scores if s["type"] != "arith"]
    ar = [s for s in scores if s["type"] == "arith"]
    out["set_tasks"] = prf(sum(s["tp"] for s in sets), sum(s["fp"] for s in sets), sum(s["fn"] for s in sets))
    out["set_tasks"]["n"] = len(sets)
    out["arith_accuracy"] = {"value": (sum(s["exact"] for s in ar) / len(ar)) if ar else None, "n": len(ar)}
    out["parse_failure_rate"] = sum(1 for s in scores if not s["parsed"]) / len(scores) if scores else None
    out["null_baseline_all_ids_f1"] = null_f1([t for t in tasks if t["type"] != "arith"])
    for key, group in (("by_type", "type"), ("by_size", "size")):
        for g in sorted({s[group] for s in scores}, key=str):
            ss = [s for s in scores if s[group] == g]
            ssets = [s for s in ss if s["type"] != "arith"]
            out[key][str(g)] = {"n": len(ss), "exact_rate": sum(s["exact"] for s in ss) / len(ss),
                                **({"f1": prf(sum(s["tp"] for s in ssets), sum(s["fp"] for s in ssets), sum(s["fn"] for s in ssets))["f1"]} if ssets else {})}
    return out


def score_all(suite, answers):
    tasks = suite["tasks"]
    scores = [score_task(t, answers.get(t["id"], "")) for t in tasks]
    return scores, aggregate(tasks, scores)


def cmd_score(a):
    suite = json.load(open(a.suite, encoding="utf8"))
    answers = json.load(open(a.answers, encoding="utf8"))
    missing = [t["id"] for t in suite["tasks"] if t["id"] not in answers]
    scores, agg = score_all(suite, answers)
    agg["missing_answers"] = missing
    print(json.dumps(agg, indent=1))
    return 0


def ask(prompt, model, budget):
    cmd = ["claude", "-p", "--output-format", "json", "--no-session-persistence", "--tools", "", "--max-budget-usd", str(budget)]
    if model:
        cmd += ["--model", model]
    p = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=300)
    if p.returncode:
        return None, {"error": (p.stderr or "")[:200]}
    try:
        d = json.loads(p.stdout)
    except ValueError:
        return p.stdout, {}
    u = d.get("usage") or {}
    return d.get("result", ""), {"cost_usd": d.get("total_cost_usd"), "input": u.get("input_tokens"), "output": u.get("output_tokens"),
                                 "cache_read": u.get("cache_read_input_tokens")}


def cmd_run(a):
    if not a.yes_spend:
        print("This spends tokens (one model call per task). Re-run with --yes-spend to confirm.")
        return 2
    suite = json.load(open(a.suite, encoding="utf8"))
    answers, usage, spent = {}, {}, 0.0
    for t in suite["tasks"]:
        left = a.max_budget_usd - spent
        if left <= 0:
            print("budget reached; remaining tasks not run (reported as missing)")
            break
        text, u = ask(t["prompt"], a.model, min(left, a.max_budget_usd))
        answers[t["id"]] = text or ""
        usage[t["id"]] = u
        spent += u.get("cost_usd") or 0.0
    scores, agg = score_all({"tasks": [t for t in suite["tasks"] if t["id"] in answers]}, answers)
    agg["missing_answers"] = [t["id"] for t in suite["tasks"] if t["id"] not in answers]
    agg["model"] = a.model
    agg["variant"] = a.variant
    agg["cost_usd_total"] = spent if any(u.get("cost_usd") is not None for u in usage.values()) else "MISSING"
    agg["tag"] = "measured: scores and cost from this run; suite is declared"
    if a.out:
        json.dump(agg, open(a.out, "w", encoding="utf8"), indent=1)
    print(json.dumps(agg, indent=1))
    return 0


def cmd_compare(a):
    b, c = (json.load(open(p, encoding="utf8")) for p in (a.before, a.after))
    for label, get in (("set F1", lambda x: x["set_tasks"]["f1"]), ("arith accuracy", lambda x: x["arith_accuracy"]["value"]),
                       ("parse failures", lambda x: x["parse_failure_rate"])):
        x, y = get(b), get(c)
        print("%-15s before %s after %s" % (label, "MISSING" if x is None else "%.3f" % x, "MISSING" if y is None else "%.3f" % y))
    n = min(b["n_tasks"], c["n_tasks"])
    print("n tasks: %d vs %d. %s" % (b["n_tasks"], c["n_tasks"], "Small suite: treat differences under ~0.1 as noise, not as a change." if n < 30 else "Check the spread across seeds before trusting a small difference."))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("make"); m.add_argument("--seed", type=int, default=1); m.add_argument("--repeats", type=int, default=2); m.add_argument("--out", required=True); m.set_defaults(f=cmd_make)
    s = sub.add_parser("score"); s.add_argument("--suite", required=True); s.add_argument("--answers", required=True); s.set_defaults(f=cmd_score)
    r = sub.add_parser("run"); r.add_argument("--suite", required=True); r.add_argument("--model"); r.add_argument("--variant", default="default")
    r.add_argument("--max-budget-usd", type=float, default=0.5); r.add_argument("--yes-spend", action="store_true"); r.add_argument("--out"); r.set_defaults(f=cmd_run)
    c = sub.add_parser("compare"); c.add_argument("before"); c.add_argument("after"); c.set_defaults(f=cmd_compare)
    a = ap.parse_args(argv)
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
