# token-budget

A Claude Code skill that cuts token cost **toward a goal you set**, and proves it with your own past usage.

You say: "cut as much as possible, tests must still pass" (a number like 30% is a floor, not a ceiling). The skill measures a baseline from your local transcripts, picks levers that match the measured cause (context growth, cache misses, output length, tool rounds, model choice), and re-measures.

- **Download**: `docs/downloads/token-budget.zip` (or the project page in `docs/`).
- **Install**: unzip into `~/.claude/skills/`.
- **Measure past usage**: `python scripts/usage_report.py report --since YYYY-MM-DD --json baseline.json` (local, read-only, counts only).
- **Feedback**: please open an issue with the template ("Feedback"): your goal, whether it was met, your numbers, what was missing. No transcript text.

## Honest limits
- Cost is an estimate from list prices in `prices.json` (declared; verify). Subscription users do not pay these amounts.
- The parser reads Claude Code's local jsonl format, which is not officially documented. It was checked against one real transcript.
- Transcripts older than ~30 days are deleted by default.
- Sources and which claims are unverified: `skills/token-budget/REFERENCES.md`.

## Develop
```
python -m unittest discover tests
python tools/build.py            # builds the zip; --owner NAME fills links
```
Licence: MIT (see `LICENSE`).

## Daily benchmark (publisher's own results)

`tools/daily.py` measures the previous local day from Claude Code transcripts, backfills gaps (up to 30 days),
compares with the first-week baseline and the recent median, applies a few declared rules to suggest improvements,
and runs two free analyses: `scripts/addressable.py` prices each lever against your own history, and a complexity-adjusted comparison judges tasks of the same size against the baseline. It keeps the detail PRIVATE in `~/.claude/token-budget/data` (per-day rows, estimated dollars, the full review). Only `docs/data/summary.json` is published: weekly indexes against your own baseline (baseline = 100), no dollars, no per-day rows, an honest verdict, and for every metric the smallest change its day-to-day noise could detect.
`tools/run_daily.ps1` wraps it for a Windows scheduled task; `--no-push` writes files without publishing.
Thresholds in `RULES` are declared heuristics, not sourced values. Days with fewer than 30 requests raise no cost finding.

## Subagent regulation

`skills/token-budget/scripts/agents.py` reports spend per subagent type and run, derives a budget policy from your own
history (p90, needs 10+ runs per type), and ships opt-in hooks: a PreToolUse guard on `Agent` (warn, or deny in `block`
mode), a SubagentStart note giving each agent its budget and a `self` command to check its own spend, and a SubagentStop
ledger. `install-hooks` only prints the settings snippet. Hooks fail open. Limits act at launch: a running agent cannot be
stopped by a hook, only advised.

## Precision of your real work (no extra spend)

Tokens alone can mislead, so each day's work is scored from the transcripts already on disk. `tasks.py` splits the log into
tasks (one real message plus what followed) and records whether the next message corrected or re-opened it, whether tests
passed after the last edit, retries, and cost per uncorrected task. The first-pass rate is reported as a range with Wilson
intervals, because no complaint is not proof of correctness; `tasks.py audit` lets you grade a sample to measure how wrong the
keyword labels are. `quality.py` adds free proxies (tool errors, re-edits). `precision.py` is an optional known-answer
benchmark that spends tokens and runs only with `--yes-spend`. The daily review compares each day with the recent median and
raises a "false saving" only when the precision drop is statistically solid.

### Rated acceptance (the measure that counts)

The keyword labels only screen. The owner rates a random sample of follow-ups on a 5-step scale (1, .75, .5, .25, 0, or NA when
the reply says nothing about quality); `tasks.py degrees` reports the distribution, the mean with a bootstrap interval, and the
change before vs after the skill. Ratings stay private on the machine (task keys and scores only); only aggregates are
summarised (mean and interval only) in the published `docs/data/summary.json`.

## Benchmarks

See [BENCHMARKS.md](BENCHMARKS.md): the sourced method, what is measured today, and what is still missing.
