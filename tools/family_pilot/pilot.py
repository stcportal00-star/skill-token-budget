#!/usr/bin/env python3
"""Pilot driver. Interleaves two synthetic families in random order, runs each instance once, scores it, and summarises the spread.

  python pilot.py --sandbox <folder OUTSIDE any repo> --model qwen3:4b-instruct --per-family 2 --out result.json      (local Ollama, free)

This build only supports the local runner. A paid run on Claude is NOT part of this tool and needs the owner's explicit yes.
"""
import argparse
import json
import os
import random
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gen  # noqa: E402
import runner_ollama as RO  # noqa: E402
import score  # noqa: E402
import stats  # noqa: E402


def run_one(inst, model, runner=RO.run_agent):
    res = runner(model, inst["root"], inst["question"])
    sc = score.score_investigate(res["answer"], inst["expected"]) if inst["family"] == "investigate" else score.score_fix(inst["root"])
    return dict(res, family=inst["family"], seed=inst["seed"], ok=sc["ok"], fraction=sc["fraction"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sandbox", required=True)
    ap.add_argument("--model", default="qwen3:4b-instruct")
    ap.add_argument("--per-family", type=int, default=2)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--out", required=True)
    ap.add_argument("--min-peak-context", type=int, default=8000, help="a family is valid for the context lever only if most runs reach this context (tokens); use 150000 for Claude")
    a = ap.parse_args(argv)
    repo = os.path.abspath(os.path.join(HERE, "..", ".."))
    if os.path.abspath(a.sandbox).startswith(repo):
        ap.error("the sandbox must be outside the repository")
    insts = []
    for fam in ("investigate", "fix"):
        insts += gen.make_instances(a.sandbox, fam, [a.seed + i for i in range(a.per_family)])
    random.Random(a.seed).shuffle(insts)
    runs = []
    for i, inst in enumerate(insts):
        r = run_one(inst, a.model)
        r["order"] = i
        runs.append(r)
        print("run %d/%d %-12s seed %d requests %d ok %s equiv cost %.4f %ds" % (i + 1, len(insts), r["family"], r["seed"], r["requests"], r["ok"], r["equiv_cost"] or 0, r["seconds"]), flush=True)
        with open(a.out, "w", encoding="utf8") as f:
            json.dump({"model": a.model, "note": "LOCAL model dry run: validates the harness, does not estimate Claude's cost", "runs": runs, "summary": stats.summarise(runs, a.min_peak_context)}, f, indent=1)
    print(json.dumps(stats.summarise(runs, a.min_peak_context), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
