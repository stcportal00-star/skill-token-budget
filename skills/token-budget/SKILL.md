---
name: token-budget
description: Goal-driven token and cost reduction for long Claude Code or agentic sessions. You state a goal (for example "cut cost per task 30% without losing results"); the skill measures a baseline from past transcripts, picks the levers that fit the measured cause, applies them, and re-measures. Use when sessions feel expensive, when context passes ~150k tokens, before orchestrating many batches, or when asked to track whether cost-saving actually worked.
---

# token-budget

Work from a goal and evidence, not from a checklist. Cost = (steps x context size) for input, plus output tokens (5x the price of input on current models), plus cache misses. Find which of these dominates for this user, fix that, prove it.

## 1. Get the goal (ask once, in one message)
- Target: percent or dollar cut, or "stay under X per day". **Default goal: cut as much as possible.** If the user names a number (for example 30%), treat it as a floor, not a ceiling: once it is met, keep applying measured levers while the guardrail holds and a lever with a measured symptom remains; stop only when the next lever's measured gain is small or the guardrail is at risk.
- Guardrail: what must not get worse (result quality, test pass rate, speed).
- Window: which past period is the baseline (default: last 14 days).
Write the goal in one line at the top of `token-goal.md` in the project. Everything after is judged against it.

## 2. Measure the baseline (measured, not guessed)
```
python scripts/usage_report.py report --since YYYY-MM-DD --until YYYY-MM-DD --json baseline.json
```
Reads local transcripts (`~/.claude/projects/**/*.jsonl`, subagents included), counts tokens per request, and prints cache hit share, output share and the costliest sessions. Prints counts only, never message text. Cost is an estimate from `scripts/prices.json` (declared list prices; verify them). Unknown models show cost MISSING.
If it prints MISSING: transcripts are deleted after `cleanupPeriodDays` (default 30). Say so; do not estimate.
Cross-check with `/usage` in Claude Code (per-model tokens, cache hit line, and on subscription plans a per-skill/subagent/plugin/MCP breakdown) or OpenTelemetry (`claude_code.token.usage`, `claude_code.cost.usage`) if the user runs them.

## 3. Diagnose, then choose levers (pick by the measured cause)
| Measured symptom | Likely cause | Levers (evidence in `REFERENCES.md`) |
|---|---|---|
| Few sessions hold most of the cost; context > 150k | Context grew; every step re-reads it | Hand work to subagents so verbose output stays out; `/compact` between tasks, not mid-task; save state to a short file and restart clean |
| Cache hit share low, or sessions idle > cache TTL | Cache expired or invalidated | Keep work continuous; avoid switching model, toggling tools/MCP or fast mode mid-session (each misses the cache); check TTL setting |
| High output tokens per request | Long replies, thinking, restating | Short hand-backs, no recaps, lower `/effort` for routine steps, cap tool output |
| Many small tool rounds | One full context read per round | Independent commands in one call; independent calls in one message |
| Large always-loaded files | CLAUDE.md or memory loaded every turn | Move workflow text into skills (load on demand); keep CLAUDE.md under ~200 lines |
| Simple steps on the top model | No routing | Smaller model for simple subagents, test runs, fetching; keep the strong model for design |
| Big test or log output in context | Unbounded tool output | `tail`/`grep` the output, write full logs to a file, read the summary only |
Choose at most three levers. A lever with no measured symptom behind it is out.
**Price the levers before testing any of them (free, offline):** `python scripts/addressable.py --since <date>` replays your own history and reports, per lever, the upper bound of cost that lever could remove if it worked perfectly where it applies (context kept under a cap, cache breaks avoided, shorter replies, cheaper model for read-only subagents). Levers overlap and quality is not modelled, so read the numbers as "which levers can reach the goal at all", not as a forecast. On the author's data cost was about 44% re-reading context, 33% writing it to cache, 23% output, so only the context lever could reach 30% alone; shorter replies could not (about 5%). Spend testing effort only on levers whose bound can reach the goal.

## 4. Apply, with guardrails
- Make each change small and reversible. Never reduce what the guardrail protects (tests, evidence, citations).
- Never trade away verification to save tokens. If a lever risks quality, test it on one task first.
- Compressed "caveman" notes and image archives are optional and risky: measure recall on a sample (can the agent still find ids, hashes, numbers?) before adopting; never use them for text that is edited, grepped or copied into code.

## 4b. Subagents: see them, then regulate them
When the diagnosis points at subagents (high sidechain share, many runs, a few costly runs), use `scripts/agents.py`. Counts and estimated cost only.
```
python scripts/agents.py report  --since <date>              # spend by agent type; costliest runs
python scripts/agents.py suggest --since <date> --out ~/.claude/token-budget/policy.json   # limits derived from the user's own p90, mode "warn"
python scripts/agents.py check   --session <id> --type Explore                 # inside budget?
python scripts/agents.py self    --session <id> --agent <agentId>              # a running agent checks its own spend
python scripts/agents.py install-hooks                                         # prints the settings snippet; changes nothing
```
- **Regulate in this order:** (1) warn only; (2) per-run brief discipline (one narrow task, bounded result); (3) `downshift_model` for simple types (opt-in); (4) `mode: block` only if the user asks. Hooks are persistent config: never merge the snippet into settings without the user's explicit yes, and say what it will do.
- **Hooks (documented, see `REFERENCES.md`):** PreToolUse on `Agent` can deny or add context; SubagentStart adds the run's budget and the `self` command to the agent's context; SubagentStop records the run and flags overruns. A hook cannot stop a running agent's spend, only deny a spawn or advise: so the limits act at launch, and the agent's own `self` check is advice it may follow. Hooks fail open: an error never blocks work.
- **When you are a subagent** and `self` is offered in your context: check it at natural pauses; if "Near budget" finish the step and return a short result; if "OVER" stop and return what you have, naming what is left undone.
- Limits are derived from history (p90 of past runs, needs 10+ runs per type, else MISSING) or set by the user. Never invent a cap.

## 4c. Precision of the real work (no extra spend)
A saving that lowers quality is not a saving. Measure precision on what the user actually does every day, from the transcripts already on disk:
- `python scripts/tasks.py report --since <date>`: a TASK is one real message of the user plus everything done until their next real message. Per day: tasks, how many were followed by a clear correction or interruption, how many were re-opened with a repair verb ("fix...", "arregla...", "correggi..."), the share of edit-tasks whose last test run after the last edit passed, retries, and **cost per uncorrected task** (tokens and precision in one number).
- **The keyword labels are a weak screen.** Checked against the owner's own ratings (18 rated items), they caught 1 of 5 real rejections on the items still traceable (precision 1/1, recall 0.2, tiny sample). Partial rejections ("really ugly... add animation", "many sections feel overwhelmed") use no trigger words. So the keyword first-pass range is a trend hint only.
- **The measure that counts is the owner's rating, by degree.** `python scripts/tasks.py rate --since <date> --n 24` shows a random sample (what the AI ended with, how the owner replied); the owner rates each: 1 accepted as is, .75 minor issue, .5 partly right, .25 mostly rejected, 0 rejected, NA the reply says nothing about quality. Save `{"1":0.75,"2":"NA"}` and run `tasks.py gold --sheet <sheet> --ratings <file>`. Ratings are stored privately (keys and scores, never text) in `~/.claude/token-budget/gold.jsonl`.
- `python scripts/tasks.py degrees --install-day <date>`: distribution by degree, mean with a bootstrap interval, full-acceptance and mostly-rejected rates, and the change before vs after the skill with an interval. NA is excluded from the denominator. Need roughly 30 rated items per period to see a change and about 100 for a +/-10 point interval; below that it is an anecdote.
- `python scripts/tasks.py calibrate --since <date>` measures the keyword screen against the ratings, so its blind spots are known, not assumed.
- `python scripts/quality.py --since <date>`: free proxies (tool error rate, re-edited files, test failures). Hints only.
- **Optional, costs tokens, only with the user's yes:** `scripts/precision.py` is a known-answer benchmark on synthetic tasks (filter, needle with decoys, arithmetic). Use it when the real-work signal is too sparse to judge a lever, never as a default.
- The daily review asks for more ratings until there are enough, flags a drop in rated acceptance only when its 95% interval is wholly below zero, and raises the keyword-based cost/first-pass findings with an explicit weak-signal warning. Declared thresholds.

## 5. Re-measure and judge honestly
```
python scripts/usage_report.py report --since <after-start> --json after.json
python scripts/usage_report.py compare baseline.json after.json --goal-pct 30
```
Report: floor MET / NOT MET, the cost-per-request change, what else changed (different workload, different model). A drop caused by doing less work is not a saving. **Judge it on tasks of the same complexity, not on raw averages:** cost per task varies enormously (a typical task is about 4 times cheaper or dearer than the next), so a before/after average mostly measures the mix of work. `tools/daily.py` publishes a complexity-adjusted comparison (cost of a task against baseline tasks with the same files edited, tests run and prompt size, leave-one-day-out, days as the unit, 99% interval because it is read daily). It also states what the baseline could ever detect: if the answer is "no cut under 38%", do not claim a 30% result from natural work. **Meeting the floor is not the end**: list the remaining measured symptoms (step 3 table) and the expected gain of each, and apply the next one. If the floor is not met, go back to step 3 with the new numbers; do not add levers blindly. Stop when the guardrail is at risk or a further lever gains little, and say which.

## 6. Ask for feedback (once, at the end)
Tell the user: "Did this reach your goal? A short note helps others: https://github.com/stcportal00-star/skill-token-budget/issues/new?template=feedback.yml (include your before/after numbers, no transcript text)." Replace stcportal00-star with the repo owner when published.

## Honesty rules
- Tag every number: measured / sourced / declared / placeholder.
- One-session results are anecdotes. Say how many sessions support a claim.
- Vendor percentages without method are NOT VERIFIED; see `REFERENCES.md`.
