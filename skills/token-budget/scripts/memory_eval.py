#!/usr/bin/env python3
"""Phase 1: how good are session summaries? Offline, read-only on past transcripts, local model only, no cloud spend. Stdlib only.

  python memory_eval.py facts --since 2026-10-30 --n 40 --out-json facts.json     FREE, offline, no model: words needed vs naive summaries
  python memory_eval.py run   --since 2026-10-30 --n 10 --seed 1 --model qwen3-instruct-64k --out-json result.json   local LLM summaries (SLOW on CPU)

For each sampled past session:
  1. build a bounded digest of the session (your messages, assistant text, tool names/paths; long tool output is cut),
  2. ask a LOCAL Ollama model for a markdown summary with a fixed prompt (nothing leaves the machine),
  3. score the summary against the FULL transcript with deterministic code (no model grades the model):
       recall          share of KEY entities (paths, ids, hashes, URLs, PR numbers) that the summary keeps
       fabrication     share of entities in the summary that appear nowhere in the session
       compression     summary words / transcript words
  4. score two trivial summaries of the same length as null baselines: the last N words the assistant wrote, and the first N words you wrote.
KEY entity (declared heuristic): appears in a message of yours, or in the last 3 assistant messages, or at least 3 times in the session.
Summaries are PRIVATE: saved under ~/.claude/token-budget/memory-eval/. Only aggregates go into --out-json.
Limits: the summariser sees a digest, not the whole session; a small local model may be weak; recall by substring match is a proxy for
"usable memory", not proof that a later session would work better (that is phase 2, before/after).
"""
import argparse
import glob
import json
import os
import random
import re
import statistics
import sys
import time
import urllib.request
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tasks as tk  # noqa: E402

OLLAMA = "http://127.0.0.1:11434/api/chat"
PRIVATE = os.path.join(os.path.expanduser("~"), ".claude", "token-budget", "memory-eval")
SECRET = re.compile(r"(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|[A-Za-z0-9+/]{40,}={0,2})")
# entities: windows/posix paths with an extension, urls, commit-like hashes, PR/issue numbers, ids like C-0001 / REF-AB12CD, versions
ENT = re.compile(
    r"(https?://[^\s)\]>\"']+"
    r"|[A-Za-z]:[\\/][^\s)\]>\"'|]+"
    r"|(?:[\w.-]+/)+[\w.-]+\.\w{1,5}"
    r"|\b[\w-]+\.(?:py|js|mjs|ts|tsx|md|json|html|css|ps1|kt|swift|xml|yml|yaml|toml|csv|db|sql)\b"
    r"|\b[0-9a-f]{7,40}\b"
    r"|(?<![\w/])#\d{1,6}\b"
    r"|\b[A-Z]{1,6}-\d{2,6}\b"
    r"|\bv?\d+\.\d+\.\d+\b)", re.I)
PROMPT = ("You write a memory note for a future session of an AI coding assistant. Input: a digest of a past work session. "
          "Write markdown, at most {words} words, with these sections: Goal; Decisions; What was done (copy file paths, ids, commit hashes, "
          "URLs and numbers EXACTLY as written); Open items; User preferences and corrections. Use only facts present in the digest. "
          "Do not invent identifiers. Output the note only.")


def scrub(text):
    return SECRET.sub("[REDACTED]", text)


def entities(text):
    out = set()
    for m in ENT.findall(text):
        e = m.strip(".,;:)\"'").lower()
        if (len(e) >= 4 or e.startswith("#")) and not SECRET.fullmatch(m) and not re.fullmatch(r"\d+", e):
            out.add(e)
    return out


def session_messages(path):
    """(role, text) in order from a main transcript: your real messages and assistant text blocks; tool use as one-line notes."""
    msgs = []
    with open(path, encoding="utf8", errors="replace") as fh:
        for line in fh:
            if '"type":"user"' not in line and '"type":"assistant"' not in line:
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            h = tk.human_text(d)
            if h is not None and h != tk.INTERRUPT:
                msgs.append(("user", h))
                continue
            m = d.get("message")
            if d.get("type") == "assistant" and isinstance(m, dict) and isinstance(m.get("content"), list):
                for b in m["content"]:
                    if not isinstance(b, dict):
                        continue
                    if b.get("type") == "text" and b.get("text", "").strip():
                        msgs.append(("assistant", b["text"].strip()))
                    elif b.get("type") == "tool_use":
                        inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                        note = b.get("name", "tool") + " " + str(inp.get("file_path") or inp.get("command") or inp.get("pattern") or "")[:160]
                        msgs.append(("tool", note))
    return msgs


def full_text(msgs):
    return "\n".join(t for _, t in msgs)


def digest(msgs, max_chars=24000):
    """Bounded digest: keep every user message (cut at 700 chars), cut assistant text at 600, tool notes at 160; then thin evenly if still too long."""
    parts = []
    for role, t in msgs:
        t = re.sub(r"\s+", " ", t)
        cap = {"user": 700, "assistant": 600, "tool": 160}[role]
        parts.append("%s: %s" % (role.upper(), t[:cap]))
    text = "\n".join(parts)
    if len(text) <= max_chars:
        return scrub(text)
    keep = max_chars // max(1, len(text) // max(1, len(parts)))  # approx number of parts that fit
    idx = sorted({int(i * (len(parts) - 1) / max(1, keep - 1)) for i in range(keep)})
    return scrub("\n".join(parts[i] for i in idx))[:max_chars]


def key_entities(msgs):
    full = full_text(msgs)
    user = entities("\n".join(t for r, t in msgs if r == "user"))
    last = entities("\n".join(t for r, t in [m for m in msgs if m[0] == "assistant"][-3:]))
    counts = {}
    for m in ENT.findall(full):
        e = m.strip(".,;:)\"'").lower()
        counts[e] = counts.get(e, 0) + 1
    frequent = {e for e, c in counts.items() if c >= 3 and (len(e) >= 4 or e.startswith("#")) and not re.fullmatch(r"\d+", e)}
    return user | last | (frequent & entities(full))


def score(summary, msgs):
    full_l = full_text(msgs).lower()
    key = key_entities(msgs)
    s_l = summary.lower()
    kept = sum(1 for e in key if e in s_l)
    ents = entities(summary)
    fab = [e for e in ents if e not in full_l]
    words = len(summary.split())
    return {"key_entities": len(key), "recall": (kept / len(key)) if key else None,
            "summary_entities": len(ents), "fabricated": len(fab), "fabrication_rate": (len(fab) / len(ents)) if ents else None,
            "summary_words": words, "transcript_words": len(full_l.split()),
            "compression": words / max(1, len(full_l.split()))}


def baselines(msgs, words):
    last = " ".join(t for r, t in msgs if r == "assistant").split()[-words:]
    first = " ".join(t for r, t in msgs if r == "user").split()[:words]
    return " ".join(last), " ".join(first)


def ask_ollama(model, prompt, text, num_ctx=16384, timeout=900):
    body = json.dumps({"model": model, "stream": False, "options": {"temperature": 0, "num_ctx": num_ctx},
                       "messages": [{"role": "system", "content": prompt}, {"role": "user", "content": text}]}).encode()
    req = urllib.request.Request(OLLAMA, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())["message"]["content"]


def sample_sessions(root, since, n, seed, min_user_msgs, exclude=()):
    cands = []
    for p in glob.glob(os.path.join(root, "*", "*.jsonl")):
        if any(x in p for x in exclude) or datetime.fromtimestamp(os.path.getmtime(p)).astimezone() < since:
            continue
        cands.append(p)
    random.Random(seed).shuffle(cands)
    out = []
    for p in cands:
        msgs = session_messages(p)
        if sum(1 for r, _ in msgs if r == "user") >= min_user_msgs:
            out.append((p, msgs))
        if len(out) == n:
            break
    return out


def mean_ci(xs, seed=1, reps=2000):
    xs = [x for x in xs if x is not None]
    if not xs:
        return None, None, None
    r = random.Random(seed)
    ms = sorted(sum(r.choice(xs) for _ in xs) / len(xs) for _ in range(reps))
    return sum(xs) / len(xs), ms[int(0.025 * reps)], ms[int(0.975 * reps) - 1]


def cmd_run(a, summarise=None):
    since = datetime.strptime(a.since, "%Y-%m-%d").astimezone()
    root = os.path.expanduser(a.root)
    sample = sample_sessions(root, since, a.n, a.seed, a.min_user_msgs, exclude=(a.exclude or "",) if a.exclude else ())
    if not sample:
        print("MISSING: no sessions with enough messages in this window.")
        return 2
    summarise = summarise or (lambda text, words: ask_ollama(a.model, PROMPT.format(words=words), text, a.num_ctx))
    run_dir = os.path.join(PRIVATE, datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(run_dir, exist_ok=True)
    rows = []
    for i, (path, msgs) in enumerate(sample, 1):
        dg = digest(msgs)
        t0 = time.time()
        try:
            summ = scrub(summarise(dg, a.words))
        except Exception as e:  # noqa: BLE001
            print("session %d: summariser failed (%s); recorded as MISSING" % (i, e))
            rows.append({"session": i, "status": "MISSING"})
            continue
        secs = time.time() - t0
        sc = score(summ, msgs)
        last, first = baselines(msgs, max(50, sc["summary_words"]))
        sc_last, sc_first = score(last, msgs), score(first, msgs)
        with open(os.path.join(run_dir, "session-%02d.md" % i), "w", encoding="utf8", newline="\n") as f:
            f.write(summ + chr(10))
        rows.append({"session": i, "status": "ok", "seconds": round(secs, 1), "digest_chars": len(dg), "user_messages": sum(1 for r, _ in msgs if r == "user"),
                     **sc, "baseline_last_recall": sc_last["recall"], "baseline_first_recall": sc_first["recall"],
                     "baseline_last_fabrication": sc_last["fabrication_rate"]})
        print("session %2d  recall %s  fabricated %s/%s  words %d  baseline(last) recall %s  %ds" % (
            i, "n/a" if sc["recall"] is None else "%.2f" % sc["recall"], sc["fabricated"], sc["summary_entities"], sc["summary_words"],
            "n/a" if sc_last["recall"] is None else "%.2f" % sc_last["recall"], secs))
    ok = [r for r in rows if r["status"] == "ok"]
    agg = {"phase": 1, "run_date": datetime.now().date().isoformat(), "model": a.model, "sessions_sampled": len(sample), "sessions_ok": len(ok),
           "summary_word_target": a.words, "note": "offline, local model, aggregates only; summaries stay private",
           "tag": "measured by deterministic code against the full transcript; entity definition is a declared heuristic"}
    for k, label in (("recall", "recall"), ("baseline_last_recall", "baseline_last_recall"), ("baseline_first_recall", "baseline_first_recall"),
                     ("fabrication_rate", "fabrication_rate"), ("compression", "compression"), ("summary_words", "summary_words")):
        m, lo, hi = mean_ci([r.get(k) for r in ok])
        agg[label] = {"mean": m, "ci95": [lo, hi]}
    agg["sessions_without_entities"] = sum(1 for r in ok if r["recall"] is None)
    if ok and agg["recall"]["mean"] is not None and agg["baseline_last_recall"]["mean"] is not None:
        d = [r["recall"] - r["baseline_last_recall"] for r in ok if r["recall"] is not None and r["baseline_last_recall"] is not None]
        m, lo, hi = mean_ci(d)
        agg["recall_minus_last_words_baseline"] = {"mean": m, "ci95": [lo, hi], "paired_by_session": True}
    if a.out_json:
        with open(a.out_json, "w", encoding="utf8", newline="\n") as f:
            json.dump(agg, f, indent=1, sort_keys=True)
            f.write(chr(10))
    print(json.dumps({k: v for k, v in agg.items() if k not in ("note", "tag")}, indent=1))
    print("private summaries:", run_dir)
    return 0


def ranked_entities(msgs):
    """Key entities, most important first: in your messages (3), in the last assistant messages (2), plus how often they recur (max 5)."""
    full = full_text(msgs)
    user = entities("\n".join(t for r, t in msgs if r == "user"))
    last = entities("\n".join(t for r, t in [m for m in msgs if m[0] == "assistant"][-3:]))
    counts = {}
    for m in ENT.findall(full):
        e = m.strip(".,;:)\"'").lower()
        counts[e] = counts.get(e, 0) + 1
    key = key_entities(msgs)
    return sorted(key, key=lambda e: (-(3 * (e in user) + 2 * (e in last) + min(counts.get(e, 0), 5)), e))


def recall_at_budget(ordered, key, words):
    """Share of key entities kept when the summary is the ordered list cut to `words` words (an UPPER BOUND for any summary of that size)."""
    kept, used = 0, 0
    for e in ordered:
        w = len(e.split()) or 1
        if used + w > words:
            break
        used += w
        kept += 1
    return kept / len(key) if key else None


def cmd_facts(a):
    """Free and offline: how many words does a session's memory need, and how do naive summaries compare? No model is called."""
    since = datetime.strptime(a.since, "%Y-%m-%d").astimezone()
    sample = sample_sessions(os.path.expanduser(a.root), since, a.n, a.seed, a.min_user_msgs, exclude=(a.exclude,) if a.exclude else ())
    if not sample:
        print("MISSING: no sessions with enough messages in this window.")
        return 2
    budgets = [150, 350, 700]
    rows = []
    for path, msgs in sample:
        key = key_entities(msgs)
        if not key:
            rows.append({"status": "no_entities"})
            continue
        ordered = ranked_entities(msgs)
        row = {"status": "ok", "key_entities": len(key), "transcript_words": len(full_text(msgs).split()),
               "words_to_list_all": sum(len(e.split()) or 1 for e in ordered)}
        row["compression_at_full_recall"] = row["words_to_list_all"] / max(1, row["transcript_words"])
        for b in budgets:
            last, first = baselines(msgs, b)
            row["upper_bound_recall_%d" % b] = recall_at_budget(ordered, key, b)
            row["last_words_recall_%d" % b] = score(last, msgs)["recall"]
            row["first_words_recall_%d" % b] = score(first, msgs)["recall"]
        rows.append(row)
    ok = [r for r in rows if r["status"] == "ok"]
    agg = {"phase": "1-facts", "run_date": datetime.now().date().isoformat(), "sessions_sampled": len(sample), "sessions_with_entities": len(ok),
           "tag": "measured by deterministic code on past transcripts; entity definition is a declared heuristic; no model called; aggregates only",
           "upper_bound_note": "upper_bound_recall is the best any summary of that many words could do if it listed the most important entities first; it is circular by construction (same entity definition) and is a size guide, not a quality score",
           "local_model_speed": {"measured": "2026-12-01, CPU only (no GPU), model qwen3-instruct-64k, machine under load",
                                 "prompt_tokens_per_second_approx": 9, "note": "about 4,400 prompt tokens took 506 s; a 6k-token session digest would take about 11 minutes, so an LLM summary run over many sessions is not practical here yet"}}
    for k in ("key_entities", "transcript_words", "words_to_list_all", "compression_at_full_recall"):
        m, lo, hi = mean_ci([r[k] for r in ok])
        agg[k] = {"mean": m, "ci95": [lo, hi]}
    for b in budgets:
        for kind in ("upper_bound", "last_words", "first_words"):
            m, lo, hi = mean_ci([r["%s_recall_%d" % (kind, b)] for r in ok])
            agg["%s_recall_%d" % (kind, b)] = {"mean": m, "ci95": [lo, hi]}
    if a.out_json:
        with open(a.out_json, "w", encoding="utf8", newline="\n") as f:
            json.dump(agg, f, indent=1, sort_keys=True)
            f.write(chr(10))
    for k in ("key_entities", "words_to_list_all", "compression_at_full_recall"):
        print("%-28s mean %.3f (95%% CI %.3f-%.3f)" % (k, agg[k]["mean"], agg[k]["ci95"][0], agg[k]["ci95"][1]))
    for b in budgets:
        print("budget %4d words: upper bound %.2f | last-words %.2f | first-words %.2f" % (
            b, agg["upper_bound_recall_%d" % b]["mean"], agg["last_words_recall_%d" % b]["mean"], agg["first_words_recall_%d" % b]["mean"]))
    print("sessions with key entities: %d of %d sampled" % (len(ok), len(sample)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", default="~/.claude/projects")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--since", required=True)
    r.add_argument("--n", type=int, default=10)
    r.add_argument("--seed", type=int, default=1)
    r.add_argument("--model", default="qwen3-instruct-64k")
    r.add_argument("--words", type=int, default=350)
    r.add_argument("--num-ctx", dest="num_ctx", type=int, default=16384)
    r.add_argument("--min-user-msgs", dest="min_user_msgs", type=int, default=8)
    r.add_argument("--exclude", help="substring of a session path to skip (e.g. the live session)")
    r.add_argument("--out-json")
    r.set_defaults(f=cmd_run)
    fc = sub.add_parser("facts")
    fc.add_argument("--since", required=True)
    fc.add_argument("--n", type=int, default=40)
    fc.add_argument("--seed", type=int, default=1)
    fc.add_argument("--min-user-msgs", dest="min_user_msgs", type=int, default=8)
    fc.add_argument("--exclude")
    fc.add_argument("--out-json")
    fc.set_defaults(f=cmd_facts)
    a = ap.parse_args(argv)
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
