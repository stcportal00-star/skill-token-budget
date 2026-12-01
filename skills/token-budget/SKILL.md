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

## 4. Apply, with guardrails
- Make each change small and reversible. Never reduce what the guardrail protects (tests, evidence, citations).
- Never trade away verification to save tokens. If a lever risks quality, test it on one task first.
- Compressed "caveman" notes and image archives are optional and risky: measure recall on a sample (can the agent still find ids, hashes, numbers?) before adopting; never use them for text that is edited, grepped or copied into code.

## 5. Re-measure and judge honestly
```
python scripts/usage_report.py report --since <after-start> --json after.json
python scripts/usage_report.py compare baseline.json after.json --goal-pct 30
```
Report: floor MET / NOT MET, the cost-per-request change, what else changed (different workload, different model). A drop caused by doing less work is not a saving. **Meeting the floor is not the end**: list the remaining measured symptoms (step 3 table) and the expected gain of each, and apply the next one. If the floor is not met, go back to step 3 with the new numbers; do not add levers blindly. Stop when the guardrail is at risk or a further lever gains little, and say which.

## 6. Ask for feedback (once, at the end)
Tell the user: "Did this reach your goal? A short note helps others: https://github.com/stcportal00-star/skill-token-budget/issues/new?template=feedback.yml (include your before/after numbers, no transcript text)." Replace stcportal00-star with the repo owner when published.

## Honesty rules
- Tag every number: measured / sourced / declared / placeholder.
- One-session results are anecdotes. Say how many sessions support a claim.
- Vendor percentages without method are NOT VERIFIED; see `REFERENCES.md`.
